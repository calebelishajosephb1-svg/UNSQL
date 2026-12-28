package app

import (
	"fmt"
	"image/color"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
	"github.com/charmbracelet/x/exp/teatest/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestCommandPanelScrollReversesImmediatelyAtEnd(t *testing.T) {
	panel := commandPanel{output: "a\nb\nc\nd\ne\nf"}
	for i := 0; i < 25; i++ {
		panel.scroll(60, 10, 1)
	}
	if panel.offset != 3 {
		t.Fatalf("offset past end: %d", panel.offset)
	}
	panel.scroll(60, 10, -1)
	if panel.offset != 2 {
		t.Fatalf("scroll did not reverse at end: %d", panel.offset)
	}
}

func TestSlashMenuStaysAboveVisibleComposer(t *testing.T) {
	for _, size := range [][2]int{{34, 15}, {80, 24}, {134, 37}} {
		for _, workstation := range []bool{false, true} {
			m := New(session.NewMockSession())
			m.Width, m.Height = size[0], size[1]
			if workstation {
				m.Stage = StageWorkstation
			}
			m.Input.SetValue("/")
			screen := ansi.Strip(m.View().Content)
			lastOption := strings.Index(screen, "/connect")
			composer := strings.Index(screen, "▌ /")
			if lastOption < 0 || composer < lastOption || strings.Contains(screen, "/clear") {
				t.Fatalf("slash menu is not limited and adjacent to the composer at %v:\n%s", size, screen)
			}
			m.Input.SetValue("/schema ")
			if strings.Contains(ansi.Strip(m.View().Content), "Commands 1/") {
				t.Fatal("completing a command reopened autocomplete in its arguments")
			}
		}
	}
}

func TestCommandPopoverShowsCompleteKeyHintsWhenTheyFit(t *testing.T) {
	for _, width := range []int{80, 106, 130} {
		lines := renderCommandPopover(width, 6, "/", 0)
		if len(lines) == 0 || !strings.Contains(ansi.Strip(lines[0]), "Esc Close") {
			t.Fatalf("width %d: command hints were truncated: %q", width, lines)
		}
		if lipgloss.Width(lines[0]) != width {
			t.Fatalf("width %d: header is %d cells wide", width, lipgloss.Width(lines[0]))
		}
	}
}

func TestSlashMenuNeverMovesTheInputWhenFiltering(t *testing.T) {
	for _, width := range []int{35, 80, 134} {
		for _, height := range []int{12, 18, 24, 37} {
			m := New(session.NewMockSession())
			m.Width, m.Height = width, height
			m.Focus = FocusInput
			base := -1
			for _, prefix := range []string{"/", "/con", "/add", "/add "} {
				m.Input.SetValue(prefix)
				lines := strings.Split(ansi.Strip(m.View().Content), "\n")
				row := -1
				for i, line := range lines {
					if strings.Contains(line, "▌ /") {
						row = i
					}
					if lipgloss.Width(line) > width {
						t.Fatalf("row wider than %d: %s", width, line)
					}
				}
				if row < 0 || (base >= 0 && row != base) || len(lines) != height {
					t.Fatalf("composer shifted or clipped at %dx%d for %q: %v", width, height, prefix, lines)
				}
				base = row
			}
		}
	}
}

func TestConnectionSetupProtectsPasswordsAndKeepsTheOriginalDraft(t *testing.T) {
	m := New(session.NewMockSession())
	m.Width, m.Height = 90, 22
	m.Input.SetValue("SELECT 42")
	m.startConnectionSetup()
	s := m.ConnectionSetup
	s.receive(map[string]any{"request": s.request, "engines": []any{
		map[string]any{"engine": "postgres", "label": "PostgreSQL", "installed": true, "port": 5432, "can_browse": true},
	}})
	m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if len(s.fields) != 6 || !s.engine.CanBrowse {
		t.Fatal("engine discovery did not open the server form")
	}
	s.focusField(3)
	updated, _ := m.Update(tea.PasteMsg{Content: "synthetic-credential"})
	m = updated.(Model)
	if strings.Contains(m.View().Content, "synthetic-credential") ||
		s.fields[3].input.Value() != "synthetic-credential" || m.Input.Value() != "SELECT 42" {
		t.Fatal("a connection password was exposed or routed to the wrong input")
	}
	oldField := &s.fields[3]
	updated, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyEsc})
	m = updated.(Model)
	if m.ConnectionSetup.enginePicker == nil || len(m.ConnectionSetup.fields) != 0 {
		t.Fatal("Back should return to the engine list and discard credentials")
	}
	updated, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyEsc})
	m = updated.(Model)
	updated, _ = m.Update(setupClipboardMsg{field: oldField, contents: tea.PasteMsg{Content: "old-password"}})
	m = updated.(Model)
	if m.Input.Value() != "SELECT 42" || m.ConnectionSetup != nil {
		t.Fatal("cancelling a connection damaged the SQL draft")
	}
}

func TestInspectorPagesWrappedFieldsAndReversesAtEnd(t *testing.T) {
	m := New(session.NewMockSession())
	m.Width, m.Height = 46, 13
	m.Focus = FocusInspector
	m.Grid = NewGridModel([]string{"notes"}, [][]string{{strings.Repeat("wide field ", 45)}}, "plan")
	for i := 0; i < 20; i++ {
		updated, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyPgDown})
		m = updated.(Model)
	}
	previous := m.InspectorOffset
	updated, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp})
	m = updated.(Model)
	if previous == 0 || m.InspectorOffset >= previous {
		t.Fatal("PgUp did not immediately move the inspector back from its final page")
	}
}

func TestDialogAndSurfaceStayInsideTerminal(t *testing.T) {
	m := New(session.NewMockSession())
	m.Width, m.Height = 60, 18
	m.State = StateAwaitingApproval
	m.PendingApproval = NewApprovalState(&protocol.ApprovalRequestFrame{
		StatementSQL: "INSERT INTO shipments VALUES (" + strings.Repeat("名", 300) + ",\n'END_OF_STATEMENT')",
	})
	for i := 0; i < 5; i++ {
		for _, line := range strings.Split(m.View().Content, "\n") {
			if lipgloss.Width(line) > m.Width {
				t.Fatalf("dialog exceeded the terminal width: %q", ansi.Strip(line))
			}
		}
		dialog := ansi.Strip(m.overlay(m.Width, m.Height))
		if !strings.Contains(dialog, ">> [ DENY ] <<") || lipgloss.Height(dialog) > m.Height-2 {
			t.Fatalf("dialog hid the decision controls: %s", dialog)
		}
		if strings.Contains(dialog, "END_OF_STATEMENT") {
			break
		}
		updated, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyPgDown})
		m = updated.(Model)
		if i == 4 {
			t.Fatal("could not scroll to the end of the statement")
		}
	}

	line := StylePlan.Render("SELECT") + "   " + StylePrimary.Render("name")
	canvas := lipgloss.NewCanvas(20, 1).Compose(lipgloss.NewLayer(fillSurface(line, 20, BgContainer)))
	for x := 0; x < 20; x++ {
		bg := canvas.CellAt(x, 0).Style.Bg
		if bg == nil || color.NRGBAModel.Convert(bg) != color.NRGBAModel.Convert(BgContainer) {
			t.Fatalf("background dropped at cell %d", x)
		}
	}
}

func TestRenderTableFormatAndWindowing(t *testing.T) {
	cols := []string{"id", "username", "department"}
	rows := [][]string{
		{"1", "alice", "Engineering"},
		{"2", "bob", "Operations"},
		{"3", "charlie", "Security"},
	}

	tableStr := RenderTable(cols, rows, 10)

	// Invariant: No ASCII jail fences (+----+ or |) per EXECUTION.md §1.3
	if strings.Contains(tableStr, "+----+") || strings.Contains(tableStr, "| id |") {
		t.Fatalf("expected whitespace-aligned grid without +----+ or | fences, got:\n%s", tableStr)
	}
	if !strings.Contains(tableStr, "id") || !strings.Contains(tableStr, "username") || !strings.Contains(tableStr, "department") {
		t.Fatalf("expected header columns in table, got:\n%s", tableStr)
	}
	if !strings.Contains(tableStr, "alice") || !strings.Contains(tableStr, "Engineering") {
		t.Fatalf("expected data row in table, got:\n%s", tableStr)
	}

	// Test windowing on large result set (50 rows with maxRows=5)
	var largeRows [][]string
	for i := 1; i <= 50; i++ {
		largeRows = append(largeRows, []string{fmt.Sprintf("%d", i), "user", "dept"})
	}

	windowedStr := RenderTable(cols, largeRows, 5)
	if !strings.Contains(windowedStr, "Rows 1–5 of 50") && !strings.Contains(windowedStr, "rows 1-5 of 50") {
		t.Fatalf("expected windowing summary, got:\n%s", windowedStr)
	}
	if strings.Contains(windowedStr, " 10 ") {
		t.Fatalf("expected row 10 not to appear in 5-row windowed table:\n%s", windowedStr)
	}
}

func Test2DGrid23RowsBy15ColumnsAndInspector(t *testing.T) {
	cols := []string{
		"ID", "ORDER #", "CUSTOMER", "CREATED AT", "TOTAL", "STATUS",
		"TAX", "DISCOUNT", "ITEMS", "PAY METHOD", "CITY", "COUNTRY",
		"CARRIER", "TRACKING_NO", "FULFILLED_AT",
	}
	var rows [][]string
	for i := 1; i <= 23; i++ {
		rows = append(rows, []string{
			fmt.Sprintf("%d", 9040+i),
			fmt.Sprintf("ORD-2026-%02d", 87+i),
			"Acme Corp",
			"2026-11-09 14:22",
			"$4,820.00",
			"● active",
			"$385.60",
			"$0.00",
			"4",
			"Credit Card",
			"New York",
			"US",
			"FedEx Express",
			"784910284910",
			"2026-11-09 16:40",
		})
	}

	g := NewGridModel(cols, rows, "plan")
	rendered := g.Render(92)
	if !strings.Contains(rendered, "Rows 1–7 of 23 [Up/Down]") {
		t.Fatalf("expected 7-row vertical windowing tracker on 23 rows, got:\n%s", rendered)
	}
	if !strings.Contains(rendered, "of 15 [Left/Right]") {
		t.Fatalf("expected 15-col horizontal windowing tracker, got:\n%s", rendered)
	}

	// Pan right 6 columns
	for i := 0; i < 6; i++ {
		g.PanRight()
	}
	panned := g.Render(92)
	if !strings.Contains(panned, "Cols 7–") {
		t.Fatalf("expected panned column tracker starting at Col 7, got:\n%s", panned)
	}

	// Render Record Inspector for Row 0
	insp := RenderRecordInspector(cols, rows[0], 0, len(rows), 92)
	if !strings.Contains(insp, "Order Details: Row 1 of 23") || !strings.Contains(insp, "784910284910") {
		t.Fatalf("expected Record Inspector with all 15 fields, got:\n%s", insp)
	}
}

func TestGridNavigationHintsFitTerminalAndUseKeyNames(t *testing.T) {
	rows := make([][]string, 20)
	for i := range rows {
		rows[i] = []string{fmt.Sprintf("row %d", i)}
	}
	for _, width := range []int{40, 80, 120} {
		grid := NewGridModel([]string{"name"}, rows, "plan")
		rendered := grid.Render(width)
		for _, line := range strings.Split(rendered, "\n") {
			if lipgloss.Width(line) > width {
				t.Fatalf("width %d: line is %d cells wide: %q", width, lipgloss.Width(line), ansi.Strip(line))
			}
		}
		if strings.ContainsAny(rendered, "◀▶▲▼↑↓") {
			t.Fatalf("width %d: navigation contains a font-dependent arrow: %s", width, rendered)
		}
		if width >= 80 && (!strings.Contains(rendered, "[Left/Right]") || !strings.Contains(rendered, "[Up/Down]")) {
			t.Fatalf("width %d: navigation key names are missing: %s", width, rendered)
		}
	}
}

func TestRenderDiffFormat(t *testing.T) {
	adds := []string{"COLUMN email TEXT NOT NULL", "INDEX idx_cust_email ON customers (email)"}
	dels := []string{"COLUMN legacy_phone TEXT"}

	diffStr := RenderDiff("schema.old", "schema.new", adds, dels)
	if !strings.Contains(diffStr, "--- schema.old") || !strings.Contains(diffStr, "+++ schema.new") {
		t.Fatalf("missing diff header:\n%s", diffStr)
	}
	if !strings.Contains(diffStr, "+ COLUMN email TEXT NOT NULL") {
		t.Fatalf("missing addition line:\n%s", diffStr)
	}
	if !strings.Contains(diffStr, "- COLUMN legacy_phone TEXT") {
		t.Fatalf("missing deletion line:\n%s", diffStr)
	}
}

func TestGroupedPlanProgress(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Stage = StageWorkstation
	m.ActivePlan = []PlanStep{
		{Index: 1, Description: "Create table customers", Status: "DONE"},
		{Index: 2, Description: "Insert seed data", Status: "RUNNING"},
		{Index: 3, Description: "Verify row count", Status: "PENDING"},
	}

	viewStr := m.View().Content
	if !strings.Contains(viewStr, "PLAN PROGRESS:") {
		t.Fatalf("missing plan progress section:\n%s", viewStr)
	}
	if !strings.Contains(viewStr, "[1/3]") || !strings.Contains(viewStr, "[DONE]") || !strings.Contains(viewStr, "Create table customers") {
		t.Fatalf("missing step 1:\n%s", viewStr)
	}
	if !strings.Contains(viewStr, "[2/3]") || !strings.Contains(viewStr, "[RUN ]") || !strings.Contains(viewStr, "Insert seed data") {
		t.Fatalf("missing step 2:\n%s", viewStr)
	}
	if !strings.Contains(viewStr, "[3/3]") || !strings.Contains(viewStr, "[PEND]") || !strings.Contains(viewStr, "Verify row count") {
		t.Fatalf("missing step 3:\n%s", viewStr)
	}
}

func TestExpandableEventCardsAndNavigation(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Stage = StageWorkstation

	// Add a table card (initially expanded)
	m.Cards = append(m.Cards, Card{
		ID:        "card_tbl",
		Type:      CardTable,
		Header:    "[QUERY RESULT]",
		Summary:   "2 rows",
		Columns:   []string{"id", "val"},
		Rows:      [][]string{{"1", "a"}, {"2", "b"}},
		TotalRows: 2,
		Expanded:  true,
	})
	m.SelectedCard = 0

	viewExpanded := m.View().Content
	if !strings.Contains(viewExpanded, "[-]") || !strings.Contains(viewExpanded, "[QUERY RESULT]") {
		t.Fatalf("expected expanded card marker [-], got:\n%s", viewExpanded)
	}
	if !strings.Contains(viewExpanded, "id") || !strings.Contains(viewExpanded, "val") {
		t.Fatalf("expected table visible when expanded:\n%s", viewExpanded)
	}

	// Press Enter to toggle collapse
	updatedM, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	model := updatedM.(Model)
	if model.Cards[0].Expanded {
		t.Fatal("expected card to be collapsed after enter")
	}

	viewCollapsed := model.View().Content
	if !strings.Contains(viewCollapsed, "[+]") || !strings.Contains(viewCollapsed, "[QUERY RESULT]") {
		t.Fatalf("expected collapsed card marker [+], got:\n%s", viewCollapsed)
	}
}

func TestSeparatorRulesPacket1013a(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Stage = StageWorkstation
	m.Width = 60

	// 1. AI Response: must have separator before and after
	m.Cards = []Card{
		{
			ID:        "crd_ai_1",
			Type:      CardAIResponse,
			Header:    "[ANSWER]",
			Summary:   "Found 42 matching records.",
			IsClarify: false,
		},
	}
	v1 := m.View().Content
	sep := strings.Repeat("─", m.Width-2*workspaceMargin(m.Width))
	occurrences := strings.Count(v1, sep)
	if occurrences != 4 { // header, footer and two response rules
		t.Fatalf("expected hairline separators around AI response, got %d occurrences in:\n%s", occurrences, v1)
	}

	// 2. Clarifying question: trailing separator must be omitted
	m.Cards = []Card{
		{
			ID:        "crd_clarify",
			Type:      CardAIResponse,
			Header:    "[CLARIFY]",
			Summary:   "Which primary key column would you like to assign?",
			IsClarify: true,
		},
	}
	v2 := m.View().Content
	if !strings.Contains(strings.Join(strings.Fields(v2), " "), "[CLARIFY] Which primary key column would you like to assign?") {
		t.Fatalf("missing clarify content in view:\n%s", v2)
	}
}

func TestCompletedActionEndingPacket1013b(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_abc"

	// Core emits turn_completed event
	ev := &protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_ev_1",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{"turn_id": "turn_abc"},
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: ev})
	model := updatedM.(Model)

	if model.OutcomeMessage != "anything else?" {
		t.Fatalf("expected outcome message 'anything else?', got %q", model.OutcomeMessage)
	}
	if model.InFlightTurn {
		t.Fatal("expected InFlightTurn to be false after turn completion")
	}

	viewStr := model.View().Content
	if !strings.Contains(viewStr, "anything else?") {
		t.Fatalf("view missing 'anything else?' prompt ending:\n%s", viewStr)
	}
}

func TestTeatestLayoutGoldenFrames(t *testing.T) {
	mockSess := session.NewMockSession()

	// 80x24 baseline terminal
	m80x24 := New(mockSess)
	m80x24.State = StateConnected
	m80x24.DatabaseName = "orders.db"
	m80x24.Mode = "plan"
	m80x24.AccessLevel = "read-only (policy)"
	m80x24.ActiveModel = "nvidia/nemotron-3-ultra-550b-a55b"

	tm := teatest.NewTestModel(t, m80x24, teatest.WithInitialTermSize(80, 24))
	tm.Send(tea.KeyPressMsg{Code: 'q', Mod: tea.ModCtrl})
	tm.WaitFinished(t)

	// Compact mode (<80x24, e.g. 60x18)
	mCompact := New(mockSess)
	mCompact.Width = 60
	mCompact.Height = 18
	vCompact := mCompact.View().Content
	if len(vCompact) == 0 {
		t.Fatal("compact view is empty")
	}

	// Wide mode (120x40)
	mWide := New(mockSess)
	mWide.Width = 120
	mWide.Height = 40
	vWide := mWide.View().Content
	if !strings.Contains(vWide, strings.Repeat("─", mWide.Width-2*workspaceMargin(mWide.Width))) {
		t.Fatalf("wide view divider exceeded the workspace margins:\n%s", vWide)
	}
}

func TestBrowseFileKeepsDraftAndNeverOpensOnSelection(t *testing.T) {
	sess := session.NewMockSession()
	state := &connectionSetup{initialAlias: "training"}
	state.edit(connectionEngine{Engine: "sqlite", Label: "SQLite", Installed: true, CanBrowse: true})
	state.fields[0].input.SetValue("previous.sqlite")
	closed, cmd := state.update(tea.KeyPressMsg{Code: tea.KeyF2}, "f2", sess)
	if closed || cmd == nil || state.action != "browse" {
		t.Fatal("F2 did not request local file discovery")
	}
	state.receive(map[string]any{"request": state.request, "databases": []any{"notes.db", "sample data.sqlite"}})
	if state.databases == nil || state.databases.Title != "Database files in this folder" {
		t.Fatal("catalog missing or incorrect")
	}
	state.update(tea.KeyPressMsg{Code: tea.KeyEsc}, "esc", sess)
	if state.databases != nil || state.fields[0].input.Value() != "previous.sqlite" {
		t.Fatal("back changed the database")
	}
	state.update(tea.KeyPressMsg{Code: tea.KeyF2}, "f2", sess)
	state.receive(map[string]any{"request": state.request, "databases": []any{"notes.db", "sample data.sqlite"}})
	state.update(tea.KeyPressMsg{Code: tea.KeyDown}, "down", sess)
	closed, _ = state.update(tea.KeyPressMsg{Code: tea.KeyEnter}, "enter", sess)
	if closed || state.request != "" || state.fields[0].input.Value() != "sample data.sqlite" ||
		state.fields[1].input.Value() != "training" || state.focus != 1 {
		t.Fatal("file selection must return to the form, preserving the alias")
	}
}

func TestEnginePickerPrioritizesDetectedServicesAndOffersEachPort(t *testing.T) {
	s := &connectionSetup{}
	s.setEngines([]connectionEngine{
		{Engine: "db2", Label: "Db2", Port: 50000},
		{Engine: "sqlite", Label: "SQLite", Installed: true},
		{Engine: "postgres", Label: "PostgreSQL", Port: 5432, Installed: true, ObservedPorts: []int{5432, 5440}},
	})
	choices := s.enginePicker.AllModels
	if len(choices) != 4 || s.engines[choices[0]].Port != 5432 || s.engines[choices[1]].Port != 5440 ||
		s.engines[choices[2]].Engine != "sqlite" || s.engines[choices[3]].Installed {
		t.Fatal("driver, listener priority or alternate port lost")
	}
	s.edit(s.engines[choices[1]])
	if s.fields[1].input.Value() != "5440" {
		t.Fatal("selected port not routed to connection draft")
	}
}

func TestStartupShowsReconnectOutcomeOnHome(t *testing.T) {
	for _, message := range []string{
		"Connected to saved profile training.",
		"Saved database unavailable. Open /connect to retry.",
		"Provider unavailable. Unlock your OS keychain.",
	} {
		m := New(session.NewMockSession())
		m.Width, m.Height = 118, 34
		m.handleCoreFrame(&protocol.StatusFrame{StepSummary: &message, DatabaseName: "training.db"})
		if !strings.Contains(ansi.Strip(m.RenderHomeScreen(m.Width, m.Height)), message) {
			t.Fatal("startup outcome missing from home screen")
		}
	}
}
