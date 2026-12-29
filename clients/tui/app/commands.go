package app

import "strings"

// The menu and the command guide share this list. Keep compatibility spellings
// and wire protocol names out of the visible command vocabulary.
var DefaultSlashCommands = []SlashCommandItem{
	{"/connect", "Add or switch databases", "database drivers engines profiles saved add open switch use connections"},
	{"/tables", "List tables and views", "list relations"},
	{"/describe", "Inspect columns and keys", "fields structure columns"},
	{"/model", "Choose an AI model", "provider models ai"},
	{"/workflow", "Plan or Build · /workflow plan or build", "permissions policy read-only"},
	{"/help", "See commands and shortcuts", "keys guide keyboard"},
	{"/status", "Show the current database and access", "info user details"},
	{"/disconnect", "Close the active connection", "detach"},
	{"/schema", "Show table definitions", "ddl"},
	{"/explain", "Show a read query’s execution plan", "cost performance"},
	{"/export", "Save query results to CSV", "file csv"},
	{"/more", "Next page of results", "next"},
	{"/prev", "Previous page of results", "back"},
	{"/errors", "Check the last database error", "debug"},
	{"/plan", "Review the latest plan or list saved plans", "steps"},
	{"/resume", "Continue an unfinished plan", "continue retry"},
	{"/report", "Read a turn report", "query"},
	{"/sessions", "List past sessions", "history"},
	{"/audit", "Read this session’s audit trail", "events"},
	{"/triggers", "List triggers", ""},
	{"/routines", "List functions and procedures", "functions"},
	{"/sequences", "List number sequences", ""},
	{"/source", "Read an object’s definition", "definition"},
	{"/init", "Create project guidance", "project"},
	{"/clear", "Clear the workspace view", "reset"},
	{"/exit", "Quit UNSQL", "quit"},
}

var commandAliases = map[string]string{
	"/connections": "/connect", "/use": "/connect", "/add": "/connect",
	"/conn": "/connect", "/connection": "/status", "/models": "/model", "/mode": "/workflow",
	"/session": "/sessions", "/to-csv": "/export", "/to_csv": "/export",
	"/quit": "/exit", "/list": "/tables", "/functions": "/routines",
	".help": "/help", ".tables": "/tables", ".schema": "/schema", ".quit": "/exit",
}

// A SQL block comment starts with /* and must reach the SQL router unchanged.
func isSlashCommandInput(input string) bool {
	return strings.HasPrefix(input, "/") && !strings.HasPrefix(input, "/*")
}

// canonicalCommand never lowercases SQL, file paths or profile arguments.
func canonicalCommand(line string) string {
	if !isSlashCommandInput(line) && !strings.HasPrefix(line, ".") {
		return line
	}
	token, args := line, ""
	if end := strings.IndexAny(line, " \t\r\n"); end >= 0 {
		token, args = line[:end], strings.TrimSpace(line[end:])
	}
	name := strings.ToLower(token)
	if name == "/add" && args == "" {
		return "/add"
	}
	if replacement, ok := commandAliases[name]; ok {
		name = replacement
	}
	if name == "/workflow" {
		name = "/mode"
	}
	if name == "/status" {
		name = "/connection"
	}
	if args == "" {
		return name
	}
	if name == "/connect" {
		name = "/use"
	}
	return name + " " + args
}

// Escape hatches from earlier releases are deliberately kept out of search.
func commandProblem(input string) string {
	if !isSlashCommandInput(input) {
		return ""
	}
	fields := strings.Fields(input)
	token := strings.ToLower(fields[0])
	if exactAlias(token) || token == "/undo" || token == "/trust-function" || token == "/set" {
		return ""
	}
	for _, item := range DefaultSlashCommands {
		if token == item.Command {
			return ""
		}
	}
	// Never reflect arguments (which can contain connection credentials) or
	// automatically run a suggested correction.
	best, distance := "", 3
	if len(token) <= 24 {
		for _, item := range DefaultSlashCommands {
			if d := editDistance(token, item.Command); d < distance {
				best, distance = item.Command, d
			}
		}
	}
	if best != "" {
		return "Did you mean " + best + "? Press Esc to edit your input, or open /help."
	}
	return "Use /help to see commands or type / and a keyword to search."
}

func editDistance(a, b string) int {
	row := make([]int, len(b)+1)
	for i := range row {
		row[i] = i
	}
	for i := 0; i < len(a); i++ {
		diagonal := row[0]
		row[0] = i + 1
		for j := 0; j < len(b); j++ {
			cost := 0
			if a[i] != b[j] {
				cost = 1
			}
			row[j+1], diagonal = min(min(row[j]+1, row[j+1]+1), diagonal+cost), row[j+1]
		}
	}
	return row[len(b)]
}

func exactAlias(input string) bool {
	_, ok := commandAliases[strings.ToLower(input)]
	return ok
}

func FilterSlashCommands(input string) []SlashCommandItem {
	q := strings.ToLower(strings.TrimLeft(input, " "))
	if !strings.HasPrefix(q, "/") || strings.ContainsAny(q, " \t\r\n") {
		return nil
	}
	lookup := strings.TrimPrefix(q, "/")
	if canonical, ok := commandAliases[q]; ok {
		q = canonical
	}
	var direct, related []SlashCommandItem
	for _, item := range DefaultSlashCommands {
		switch {
		case item.Command == q:
			return []SlashCommandItem{item}
		case strings.HasPrefix(item.Command, q):
			direct = append(direct, item)
		case len(lookup) >= 2 && strings.Contains(" "+item.Keywords, " "+lookup):
			related = append(related, item)
		}
	}
	if len(direct) > 0 {
		return direct
	}
	return related
}

func (item SlashCommandItem) hint() string {
	switch item.Command {
	case "/describe":
		return "<table>  ·  " + item.Description
	case "/source":
		return "<object>  ·  " + item.Description
	case "/explain":
		return "<SELECT …>  ·  " + item.Description
	case "/report":
		return "<turn_id>  ·  " + item.Description
	}
	return item.Description
}

func commandGuide() string {
	var b strings.Builder
	b.WriteString("Ctrl+O  Connect    F5  Add    F6  Model    Tab  Plan / Build\n")
	b.WriteString("Type / and a keyword. Use Up/Down to choose, Enter to open, Esc to go back.\n")
	b.WriteString("For a saved database, type /connect followed by its profile name.\n")
	for _, item := range DefaultSlashCommands {
		if title := map[string]string{"/connect": "Start here", "/status": "Database & results", "/plan": "Review & history", "/triggers": "Database objects", "/init": "Workspace"}[item.Command]; title != "" {
			b.WriteString("\n" + title + "\n")
		}
		b.WriteString(item.Command + strings.Repeat(" ", 17-len(item.Command)) + item.hint() + "\n")
	}
	return b.String()
}
