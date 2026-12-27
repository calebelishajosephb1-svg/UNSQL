package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/ansi"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestMaskedProviderAndPickerWidths(t *testing.T) {
	p := &providerSetup{}
	p.profilesMenu(map[string]any{"profiles": []any{}})
	p.edit(savedProvider{})
	p.fields[2].input.SetValue(strings.Repeat("private", 6))
	p.move(2)
	for _, w := range []int{34, 42, 63, 80, 126} {
		screen := p.render(w, 22)
		if strings.Contains(screen, "private") || !strings.Contains(screen, "API key") {
			t.Fatal("Key must be hidden and the masked field visible")
		}
		for _, row := range strings.Split(screen, "\n") {
			if ansi.StringWidth(row) > w {
				t.Fatalf("provider form overflow at %d", w)
			}
		}
	}
	p.update(tea.KeyPressMsg{Code: tea.KeyEsc}, "esc", nil)
	if p.fields != nil || p.picker == nil {
		t.Fatal("Esc must discard the draft and return to the profile chooser")
	}
	for _, row := range strings.Split(p.render(110, 30), "\n") {
		if strings.Contains(row, "Filter:") && strings.HasSuffix(ansi.Strip(row), "…│") {
			t.Fatal("Filter displaced the right border")
		}
	}
}

func TestProviderCatalogSelectAndRejectDuplicates(t *testing.T) {
	p := &providerSetup{}
	p.profilesMenu(map[string]any{"profiles": []any{map[string]any{"alias": "example", "model": "test-id"}}})
	p.edit(savedProvider{})
	p.fields[0].input.SetValue("EXAMPLE")
	if p.send(nil, "save") != nil || !strings.Contains(p.message, "already exists") {
		t.Fatal("Adding a profile must not overwrite an existing key")
	}
	p.receive(map[string]any{"models": []any{"a", "b"}})
	p.update(tea.KeyPressMsg{Code: tea.KeyDown}, "down", nil)
	p.update(tea.KeyPressMsg{Code: tea.KeyEnter}, "enter", nil)
	if p.catalog != nil || p.fields[3].input.Value() != "b" || p.focus != 3 {
		t.Fatal(" catalog choice did not return focus to the model ID")
	}
}

func TestOpenConnectionSetupOnlyForActiveRequest(t *testing.T) {
	m := New(session.NewMockSession())
	m.InFlightTurn = true
	m.ActiveRequestID = "current"
	f := &protocol.EventFrame{EventType: "profile_result", Payload: map[string]any{
		"request_id": "expired", "alias": "test", "open_setup": true,
	}}
	other, _ := m.Update(CoreFrameMsg{Frame: f})
	if other.(Model).ConnectionSetup != nil {
		t.Fatal("A stale event must not open a masked dialog")
	}
	f.Payload["request_id"] = "current"
	value, cmd := m.Update(CoreFrameMsg{Frame: f})
	m = value.(Model)
	if cmd == nil || m.ConnectionSetup == nil || m.ConnectionSetup.initialAlias != "test" {
		t.Fatal("Expected setup discovery with profile prefilled")
	}
}
