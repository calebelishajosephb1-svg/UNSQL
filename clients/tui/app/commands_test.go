package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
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
