package app

import (
	"encoding/json"
	"os"
	"slices"
	"strconv"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

const addConnection = "+ Add a connection"

type connectionEngine struct {
	InitialDatabase string `json:"initial_database"`
	Issue           string
	ServerDetected  bool  `json:"server_detected"`
	ObservedPorts   []int `json:"observed_ports"`
	Engine          string
	Label           string
	Port            int
	Installed       bool
	Listener        bool
	CanBrowse       bool `json:"can_browse"`
}

type setupField struct {
	label string
	input textinput.Model
}

// Discard clipboard reads that finish after focus changes. A delayed password
// paste must never be delivered to the query composer.
type setupClipboardMsg struct {
	field    *setupField
	contents tea.Msg
}

type connectionSetup struct {
	initialAlias string
	engine       connectionEngine
	options      []connectionEngine
	engines      map[string]connectionEngine
	enginePicker *ModelPickerState
	databases    *ModelPickerState
	fields       []setupField
	focus        int
	request      string
	action       string
	message      string
}

func (s *connectionSetup) send(sess session.Session, action string, draft *protocol.ConnectionDraft) tea.Cmd {
	id := generateID("frm")
	s.request, s.action, s.message = id, action, ""
	frame := &protocol.ConnectionSetupFrame{
		SchemaVersion: protocol.ProtocolVersion, FrameID: id,
		Type: "connection_setup", Action: action, Draft: draft,
	}
	return func() tea.Msg {
		return sendFrame(sess, frame)
	}
}

func (m *Model) startConnectionSetup() tea.Cmd {
	m.ActiveProfilePicker = nil
	m.ConnectionSetup = &connectionSetup{}
	return m.ConnectionSetup.send(m.Sess, "discover", nil)
}

func enginePriority(e connectionEngine) int {
	switch {
	case !e.Installed:
		return 4
	case len(e.ObservedPorts) > 0:
		return 0
	case e.Port == 0:
		return 1
	case e.Listener || e.ServerDetected:
		return 2
	default:
		return 3
	}
}

func (s *connectionSetup) setEngines(options []connectionEngine) {
	s.options = slices.Clone(options)
	slices.SortStableFunc(s.options, func(a, b connectionEngine) int {
		return enginePriority(a) - enginePriority(b)
	})
	s.fields, s.message = nil, ""
	s.engines = make(map[string]connectionEngine, len(options))
	labels := make([]string, 0, len(options))
	add := func(engine connectionEngine, status string) {
		name := engine.Label + " · " + status
		s.engines[name] = engine
		labels = append(labels, name)
	}
	for _, engine := range s.options {
		switch {
		case !engine.Installed:
			issue := engine.Issue
			if issue == "" {
				issue = "driver needed"
			}
			add(engine, issue)
		case len(engine.ObservedPorts) > 0:
			add(engine, "local service · "+strconv.Itoa(engine.Port))
			for _, port := range engine.ObservedPorts {
				if port != engine.Port {
					variant := engine
					variant.Port = port
					add(variant, "local service · "+strconv.Itoa(port))
				}
			}
		case engine.Listener:
			add(engine, "port open · "+strconv.Itoa(engine.Port))
		case engine.ServerDetected:
			add(engine, "installed · check service")
		case engine.Port == 0:
			add(engine, "browse files")
		default:
			add(engine, "enter a host")
		}
	}
	s.enginePicker = newPicker(labels, "Choose a database engine", "Type an engine name…")
}

func newSetupField(label, value, hint string) setupField {
	input := textinput.New()
	input.Prompt = ""
	input.CharLimit = 1024
	input.Placeholder = hint
	input.SetValue(value)
	return setupField{label: label, input: input}
}

func (s *connectionSetup) edit(engine connectionEngine) {
	s.engine = engine
	s.fields = nil
	s.focus = 0
	s.message = ""
	if !engine.Installed {
		extra := engine.Engine
		switch extra {
		case "mariadb":
			extra = "mysql"
		case "access":
			extra = "mssql"
		}
		s.enginePicker = nil
		s.message = "Source install: uv sync --locked --inexact --extra " + extra
		if os.Getenv("UNSQL_BUNDLED_ENTRY") != "" {
			s.message = "This build omits that driver. Check the README platform table or use a source install."
			if engine.Issue != "" && (engine.Engine == "access" || engine.Engine == "mssql") {
				s.message = engine.Issue + ". Install the matching system driver, then reopen F5."
			}
		}
		return
	}
	if engine.Port != 0 {
		host := newSetupField("Host", "127.0.0.1", "Database host")
		port := newSetupField("Port", strconv.Itoa(engine.Port), "1–65535")
		account := newSetupField("Account", "", "Database username")
		secret := newSetupField("Password", "", "Database password")
		secret.input.EchoMode = textinput.EchoPassword
		s.fields = append(s.fields, host, port, account, secret)
	}
	label, hint := "Database", "Enter a name or press F2 to browse"
	if engine.Port == 0 {
		label, hint = "Database file", "F2 Browse files · path or :memory:"
	} else if !engine.CanBrowse {
		hint = "Service name or database alias"
	}
	if engine.Engine == "access" {
		hint = "F2 Browse files · .accdb or .mdb path"
	}
	s.fields = append(s.fields, newSetupField(label, engine.InitialDatabase, hint), newSetupField("Profile name", s.initialAlias, "e.g. reporting-db"))
	s.fields[0].input.Focus()
	s.enginePicker = nil
}

func (s *connectionSetup) focusField(index int) tea.Cmd {
	s.fields[s.focus].input.Blur()
	s.focus = index
	return s.fields[s.focus].input.Focus()
}

func (s *connectionSetup) submit(sess session.Session, action string) tea.Cmd {
	draft := &protocol.ConnectionDraft{
		Engine: s.engine.Engine, Database: s.fields[len(s.fields)-2].input.Value(),
		Alias: s.fields[len(s.fields)-1].input.Value(),
	}
	if s.engine.Port != 0 {
		port, err := strconv.Atoi(strings.TrimSpace(s.fields[1].input.Value()))
		if err != nil || port < 1 || port > 65535 {
			s.message = "Port must be a number from 1 to 65535."
			return s.focusField(1)
		}
		draft.Host, draft.Port = s.fields[0].input.Value(), port
		draft.User, draft.Password = s.fields[2].input.Value(), s.fields[3].input.Value()
	}
	return s.send(sess, action, draft)
}

func (s *connectionSetup) update(msg tea.Msg, key string, sess session.Session) (bool, tea.Cmd) {
	if s.request != "" {
		return key == "esc" && s.action == "discover", nil
	}
	if s.enginePicker != nil {
		if key == "ctrl+r" {
			return false, s.send(sess, "discover", nil)
		}
		name, closed, cmd := s.enginePicker.Update(msg)
		if engine, ok := s.engines[name]; ok {
			s.edit(engine)
			return false, nil
		}
		return closed, cmd
	}
	if s.databases != nil {
		name, closed, cmd := s.databases.Update(msg)
		if name != "" {
			s.fields[len(s.fields)-2].input.SetValue(name)
			s.databases = nil
			return false, s.focusField(len(s.fields) - 1)
		}
		if closed {
			s.databases = nil
		}
		return false, cmd
	}
	if key == "esc" {
		if len(s.options) != 0 {
			s.setEngines(s.options)
			return false, nil
		}
		return true, nil
	}
	if len(s.fields) == 0 {
		return false, nil
	}
	switch key {
	case "ctrl+v":
		field := &s.fields[s.focus]
		return false, func() tea.Msg {
			return setupClipboardMsg{field: field, contents: textinput.Paste()}
		}
	case "ctrl+u":
		s.fields[s.focus].input.Reset()
		return false, nil
	case "tab", "down":
		return false, s.focusField((s.focus + 1) % len(s.fields))
	case "shift+tab", "up":
		return false, s.focusField((s.focus + len(s.fields) - 1) % len(s.fields))
	case "enter":
		if s.focus == len(s.fields)-1 {
			return false, s.submit(sess, "save")
		}
		return false, s.focusField(s.focus + 1)
	case "ctrl+s":
		return false, s.submit(sess, "save")
	case "f4":
		return false, s.submit(sess, "connect")
	case "f2":
		if s.engine.CanBrowse {
			return false, s.submit(sess, "browse")
		}
		s.message = "Enter the database or service name directly for this engine."
		return false, nil
	}
	var cmd tea.Cmd
	s.fields[s.focus].input, cmd = s.fields[s.focus].input.Update(msg)
	return false, cmd
}

func (s *connectionSetup) receive(payload map[string]any) {
	if s.request == "" || payload["request"] != s.request {
		return
	}
	s.request = ""
	s.message, _ = payload["message"].(string)
	if raw, ok := payload["engines"]; ok {
		var options []connectionEngine
		data, _ := json.Marshal(raw)
		if json.Unmarshal(data, &options) == nil {
			s.setEngines(options)
		}
	}
	if raw, ok := payload["databases"].([]any); ok {
		var names []string
		for _, value := range raw {
			if name, ok := value.(string); ok {
				names = append(names, name)
			}
		}
		if len(names) > 0 {
			if s.engine.Port == 0 {
				s.databases = newPicker(names, "Database files in this folder", "Filter files…")
			} else {
				s.databases = newPicker(names, "Choose a database", "Filter accessible databases…")
			}
		} else {
			s.message = "No databases were returned. Enter a name directly."
			if s.engine.Port == 0 {
				s.message = "No matching files here. Enter a path to an existing file."
			}
		}
	}
}

func (s *connectionSetup) render(width, height int) string {
	width = min(82, width)
	if s.enginePicker != nil {
		hint := "Ctrl+R Rescan   Esc Back"
		if s.request != "" {
			hint = "Checking local drivers and services…   Esc Close"
		} else if s.message != "" {
			hint = s.message
		}
		return s.enginePicker.render(width, height-1) + "\n" + StyleMuted.Render(ansi.Truncate("  "+hint, width, "…"))
	}
	if s.databases != nil {
		return s.databases.render(width, height)
	}
	if height < 10 || width < 27 {
		return "Resize to set up a connection\nEsc  Close"
	}
	title := "Add a connection"
	if s.engine.Label != "" {
		title += "  /  " + s.engine.Label
	}
	rows := []string{StylePlan.Render(title), ""}
	visible := min(len(s.fields), max(1, height-8))
	start := min(max(0, s.focus-visible+1), len(s.fields)-visible)
	for i := start; i < start+visible; i++ {
		item := s.fields[i]
		item.input.SetWidth(max(4, width-22))
		marker := "  "
		if i == s.focus {
			marker = StylePlan.Render("› ")
		}
		label := item.label + strings.Repeat(" ", max(1, 15-len(item.label)))
		rows = append(rows, marker+StyleSecondary.Render(label)+item.input.View())
	}
	if s.request != "" {
		status := "Connecting…"
		if s.action == "discover" {
			status = "Checking installed drivers and local ports…"
		} else if s.action == "browse" {
			status = "Signing in to list accessible databases…"
			if s.engine.Port == 0 {
				status = "Finding database files in this folder…"
			}
		}
		rows = append(rows, "", StylePlan.Render(status))
	} else if s.message != "" {
		for _, line := range strings.Split(ansi.Wrap(displayText(s.message), width-4, ""), "\n") {
			rows = append(rows, StyleWarning.Render(line))
		}
	}
	if len(s.fields) > 0 {
		enter := "Enter Next"
		if s.focus == len(s.fields)-1 {
			enter = "Enter Save & connect"
		}
		rows = append(rows, "", StyleMuted.Render(enter+"   Tab Field   F4 Connect once"))
		if s.engine.CanBrowse && s.engine.Port == 0 {
			rows = append(rows, StyleMuted.Render("F2 Browse files   Ctrl+S Save & connect   Esc Back"))
		} else if s.engine.CanBrowse {
			rows = append(rows, StyleMuted.Render("F2 Browse databases   Ctrl+S Save & connect   Esc Back"))
		} else {
			rows = append(rows, StyleMuted.Render("Ctrl+S Save & connect   Esc Back"))
		}
	} else {
		rows = append(rows, "", StyleMuted.Render("Esc Back"))
	}
	for i := range rows {
		rows[i] = ansi.Truncate(rows[i], width-4, "…")
	}
	return lipgloss.NewStyle().Border(lipgloss.NormalBorder()).BorderForeground(ColorPlan).
		Padding(0, 1).Width(width).Render(strings.Join(rows, "\n"))
}
