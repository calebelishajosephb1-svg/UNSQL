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
	{"/report", "Read a turn report", "query"},
	{"/sessions", "List past sessions", "history"},
	{"/audit", "Read this session’s audit trail", "events"},
	{"/triggers", "List triggers", ""},
	{"/routines", "List functions and procedures", "functions"},
	{"/sequences", "List number sequences", ""},
	{"/source", "Read an object’s definition", "definition"},
	{"/init", "Create project guidance", "project"},
	{"/trust-function", "Pin a function hash in your settings", "pin"},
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

// canonicalCommand never lowercases SQL, file paths or profile arguments.
func canonicalCommand(line string) string {
	if !strings.HasPrefix(line, "/") && !strings.HasPrefix(line, ".") {
		return line
	}
	token, args, _ := strings.Cut(line, " ")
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
	case "/trust-function":
		return "<schema.name>  ·  " + item.Description
	case "/report":
		return "<turn_id>  ·  " + item.Description
	}
	return item.Description
}

func commandGuide() string {
	var b strings.Builder
	b.WriteString("Ctrl+O  Connect    F5  Add    F6  Model    Tab  Plan / Build\n")
	b.WriteString("Type / and a keyword. Use ↑ ↓ to choose, Enter to open, Esc to go back.\n")
	b.WriteString("For a saved database, type /connect followed by its profile name.\n")
	for i, item := range DefaultSlashCommands {
		if title := map[int]string{0: "Start here", 6: "Database & results", 14: "Review & history", 18: "Database objects", 22: "Workspace"}[i]; title != "" {
			b.WriteString("\n" + title + "\n")
		}
		b.WriteString(item.Command + strings.Repeat(" ", 17-len(item.Command)) + item.hint() + "\n")
	}
	return b.String()
}
