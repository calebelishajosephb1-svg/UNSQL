package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestVisibleCommandsHaveOneCanonicalRoute(t *testing.T) {
	seen := map[string]bool{}
	for _, item := range FilterSlashCommands("/") {
		if seen[item.Command] || !strings.Contains(commandGuide(), item.Command+" ") {
			t.Fatalf("catalog and guide disagree for %s", item.Command)
		}
		seen[item.Command] = true
		matches := FilterSlashCommands(item.Command)
		if len(matches) != 1 || matches[0] != item {
			t.Fatalf("non-unique match for %s", item.Command)
		}
	}
	for _, alias := range []string{"/connections", "/connection", "/conn", "/use", "/add", "/undo", "/mode", "/models", "/quit"} {
		if seen[alias] {
			t.Fatalf("duplicate or unavailable action %s in menu", alias)
		}
	}
	for _, q := range []string{"/con", "/connections", "/database", "/switch", "/add", "/use", "/profiles"} {
		items := FilterSlashCommands(q)
		if len(items) != 1 || items[0].Command != "/connect" {
			t.Errorf("unexpected database mapping for %s: %v", q, items)
		}
	}
	for input, want := range map[string]string{
		"/connections": "/connect", "/connect Sales": "/use Sales", "/status": "/connection",
		"/models": "/model", "/workflow build": "/mode build", "/model provider/Model": "/model provider/Model",
		"/explain SELECT 'MiXeD'": "/explain SELECT 'MiXeD'", "/quit": "/exit",
	} {
		if got := canonicalCommand(input); got != want {
			t.Errorf("%s -> %s, want %s", input, got, want)
		}
	}
}

func TestPartialExitDoesNotQuit(t *testing.T) {
	m := New(session.NewMockSession())
	m.State = StateConnected
	m.Input.SetValue("/exi")
	next, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	after := next.(Model)
	if after.Done || after.Input.Value() != "/exit" {
		t.Fatal("partial exit must complete before it can run")
	}
}

func TestLeadingSQLBlockCommentIsSubmittedAsQuery(t *testing.T) {
	sess := session.NewMockSession()
	m := New(sess)
	m.State = StateConnected
	sql := "/* local note */ CREATE TEMP TABLE scratch(id INTEGER PRIMARY KEY) WITHOUT ROWID"
	m.Input.SetValue(sql)
	next, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	after := next.(Model)
	if cmd == nil || after.CommandPanel != nil || after.LastPrompt != sql {
		t.Fatal("SQL block comment was not submitted as a query")
	}
	cmd()
	frames := sess.SentFrames()
	if len(frames) != 1 {
		t.Fatalf("expected one submitted frame, got %d", len(frames))
	}
	frame, ok := frames[0].(*protocol.SubmitRequestFrame)
	if !ok || frame.Prompt != sql {
		t.Fatalf("SQL was not sent unchanged: %#v", frames[0])
	}
}

func TestCanonicalVocabularyAndShortcuts(t *testing.T) {
	for _, item := range DefaultSlashCommands {
		if problem := commandProblem(item.Command); problem != "" {
			t.Errorf("%s blocked: %s", item.Command, problem)
		}
		if got := canonicalCommand(item.Command); got != item.Command && got != "/mode" && got != "/connection" {
			t.Errorf("unexpected wire name: %s", got)
		}
	}
	for alias, target := range commandAliases {
		if commandProblem(alias) != "" || !exactAlias(alias) {
			t.Errorf("alias missing: %s", alias)
		}
		if alias != "/add" && canonicalCommand(alias) != canonicalCommand(target) {
			t.Errorf("inconsistent alias: %s", alias)
		}
	}
	if canonicalCommand("/connect\tNorth") != "/use North" {
		t.Error("tab separator lost a profile name")
	}
}

func TestSuggestionsNeverRunOrEchoArguments(t *testing.T) {
	for _, typo := range []string{"/conect", "/conenct", "/connet"} {
		m := New(session.NewMockSession())
		m.State = StateConnected
		m.Input.SetValue(typo + " PrivateInput")
		next, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
		after := next.(Model)
		if cmd != nil || after.InFlightTurn || len(after.Cards) != 0 || after.CommandPanel == nil ||
			!strings.Contains(after.CommandPanel.output, "Did you mean /connect?") ||
			strings.Contains(after.CommandPanel.output, "PrivateInput") {
			t.Errorf("unexpected dispatch for %s", typo)
		}
	}
}

func TestEveryPublicCommandHasExactInputAndHelp(t *testing.T) {
	for _, item := range DefaultSlashCommands {
		t.Run(item.Command[1:], func(t *testing.T) {
			m := New(session.NewMockSession())
			m.State = StateConnected
			m.Input.SetValue(item.Command)
			next, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
			after := next.(Model)
			if after.CommandPanel != nil && after.CommandPanel.command == "Command unavailable" {
				t.Fatalf("catalog item has no route: %s", item.Command)
			}
			if after.Done != (item.Command == "/exit") {
				t.Fatalf("unexpected termination for %s", item.Command)
			}
			if !strings.Contains(commandGuide(), item.Command+" ") {
				t.Errorf("guide missing %s", item.Command)
			}
			if item.Command != "/help" && item.Command != "/model" && item.Command != "/export" && item.Command != "/clear" && cmd == nil {
				t.Errorf("no action for %s", item.Command)
			}
		})
	}
}
