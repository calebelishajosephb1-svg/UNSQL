package app

import (
	"errors"
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// DefaultRankedModels matches the verified free Tier 1 and backup picks
// from docs/evidence/model-matrix/preflight-2026-11-06.md (D-166, D-167).
var DefaultRankedModels = []string{
	"nvidia/nemotron-3-ultra-550b-a55b",
	"stepfun-ai/step-5-preview",
	"poolside/laguna-xs-2.1",
	"nvidia/nemotron-3.5-lightning-30b-a3b",
	"dots-studio/dots-3-note-preview:free",
	"recursive/flint-v1.0:free",
	"cohere/north-mini-code:free",
	"nvidia/nemotron-3.5-bolt-e4b",
}

// ModelPickerState manages the searchable, fixed-height scrollable model picker (Packet 10.13(d)).
type ModelPickerState struct {
	AllModels       []string
	FilterInput     textinput.Model
	FilteredIndices []int
	SelectedIndex   int
	ScrollOffset    int
	VisibleRows     int // Must be 7 rows per Packet 10.13(d)
}

// NewModelPickerState creates an initialized model picker.
func NewModelPickerState(models []string) *ModelPickerState {
	if len(models) == 0 {
		models = DefaultRankedModels
	}

	ti := textinput.New()
	ti.Placeholder = "Type to search models..."
	ti.CharLimit = 50
	ti.SetWidth(30)
	ti.Focus()

	indices := make([]int, len(models))
	for i := range models {
		indices[i] = i
	}

	return &ModelPickerState{
		AllModels:       models,
		FilterInput:     ti,
		FilteredIndices: indices,
		SelectedIndex:   0,
		ScrollOffset:    0,
		VisibleRows:     7, // Exactly 7 rows per Packet 10.13(d)
	}
}

// Update handles navigation and typing in the model picker.
func (p *ModelPickerState) Update(msg tea.Msg) (selectedModel string, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return "", true, nil

		case "enter":
			if len(p.FilteredIndices) > 0 && p.SelectedIndex >= 0 && p.SelectedIndex < len(p.FilteredIndices) {
				idx := p.FilteredIndices[p.SelectedIndex]
				return p.AllModels[idx], true, nil
			}
			return "", true, nil

		case "up":
			if p.SelectedIndex > 0 {
				p.SelectedIndex--
				if p.SelectedIndex < p.ScrollOffset {
					p.ScrollOffset = p.SelectedIndex
				}
			}
			return "", false, nil

		case "down":
			if p.SelectedIndex < len(p.FilteredIndices)-1 {
				p.SelectedIndex++
				if p.SelectedIndex >= p.ScrollOffset+p.VisibleRows {
					p.ScrollOffset = p.SelectedIndex - p.VisibleRows + 1
				}
			}
			return "", false, nil
		}
	}

	// Forward key to filter input
	var tiCmd tea.Cmd
	prevVal := p.FilterInput.Value()
	p.FilterInput, tiCmd = p.FilterInput.Update(msg)

	// If filter changed, recompute filtered list
	if p.FilterInput.Value() != prevVal {
		p.refilter()
	}

	return "", false, tiCmd
}

func (p *ModelPickerState) refilter() {
	query := strings.ToLower(strings.TrimSpace(p.FilterInput.Value()))
	var matching []int
	for i, m := range p.AllModels {
		if query == "" || strings.Contains(strings.ToLower(m), query) {
			matching = append(matching, i)
		}
	}
	p.FilteredIndices = matching
	p.SelectedIndex = 0
	p.ScrollOffset = 0
}

// Render formats the fixed-height scrollable model picker (Packet 10.13(d)).
func (p *ModelPickerState) Render(width int) string {
	if width <= 0 {
		width = 80
	}
	border := strings.Repeat("-", width-4)
	var b strings.Builder

	b.WriteString("+" + border + "+\n")
	b.WriteString(fmt.Sprintf("| MODEL SELECTOR [Filter: %s] \n", p.FilterInput.View()))
	b.WriteString("+" + border + "+\n")

	totalFiltered := len(p.FilteredIndices)
	if totalFiltered == 0 {
		b.WriteString("  (no models matching filter)\n")
		for i := 1; i < p.VisibleRows; i++ {
			b.WriteString("\n")
		}
	} else {
		// Render exactly VisibleRows rows (7 rows)
		for r := 0; r < p.VisibleRows; r++ {
			itemIdx := p.ScrollOffset + r
			if itemIdx < totalFiltered {
				actualIdx := p.FilteredIndices[itemIdx]
				modelName := p.AllModels[actualIdx]

				cursor := "  "
				if itemIdx == p.SelectedIndex {
					cursor = "> "
				}
				b.WriteString(fmt.Sprintf("%s[%d/%d] %s\n", cursor, itemIdx+1, totalFiltered, modelName))
			} else {
				b.WriteString("\n") // empty row to maintain fixed height
			}
		}
	}

	b.WriteString("+" + border + "+\n")
	posMsg := fmt.Sprintf("Scroll: [%d-%d of %d]",
		p.ScrollOffset+1, min(p.ScrollOffset+p.VisibleRows, totalFiltered), totalFiltered)
	if totalFiltered == 0 {
		posMsg = "Scroll: [0 of 0]"
	}
	b.WriteString(fmt.Sprintf("  %s | (up/down: navigate | enter: select | esc: cancel)\n", posMsg))
	b.WriteString("+" + border + "+\n")

	return b.String()
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func sendSwitchModelCmd(sess session.Session, modelID string) tea.Cmd {
	provider := "nvidia"
	if strings.Contains(modelID, ":free") || strings.Contains(modelID, "dots") || strings.Contains(modelID, "recursive") || strings.Contains(modelID, "cohere") {
		provider = "openrouter"
	}

	return func() tea.Msg {
		frame := &protocol.SwitchModelFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "switch_model",
			Provider:      provider,
			Model:         modelID,
		}
		_ = sess.Send(frame)
		return nil
	}
}

// ConnectionConfig holds connection parameters with strict secret reference enforcement (D-33).
type ConnectionConfig struct {
	Engine       string
	Database     string
	SecretRef    *string
	ConnectionID string
}

// ConnectionFormState manages declarative connection configuration with strict secret reference enforcement (D-33).
type ConnectionFormState struct {
	EngineInput    textinput.Model
	DatabaseInput  textinput.Model
	SecretRefInput textinput.Model
	ActiveField    int // 0: Engine, 1: Database, 2: SecretRef
	ErrorMessage   string
}

// NewConnectionFormState creates an initialized connection form.
func NewConnectionFormState(currentEngine, currentDB string) *ConnectionFormState {
	eInput := textinput.New()
	eInput.Placeholder = "sqlite, postgres, duckdb..."
	eInput.SetValue(currentEngine)
	eInput.Focus()

	dInput := textinput.New()
	dInput.Placeholder = "database name or path..."
	dInput.SetValue(currentDB)

	sInput := textinput.New()
	sInput.Placeholder = "env:NAME or keyring:NAME (no plaintext secrets, D-33)"
	sInput.SetWidth(45)

	return &ConnectionFormState{
		EngineInput:    eInput,
		DatabaseInput:  dInput,
		SecretRefInput: sInput,
		ActiveField:    0,
	}
}

// Update handles navigation and text entry across connection fields.
func (c *ConnectionFormState) Update(msg tea.Msg) (cfg *ConnectionConfig, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return nil, true, nil

		case "tab", "down":
			c.ActiveField = (c.ActiveField + 1) % 3
			c.focusActive()
			return nil, false, nil

		case "shift+tab", "up":
			c.ActiveField = (c.ActiveField + 2) % 3
			c.focusActive()
			return nil, false, nil

		case "enter":
			engine := strings.TrimSpace(c.EngineInput.Value())
			if engine == "" {
				engine = "sqlite"
			}
			database := strings.TrimSpace(c.DatabaseInput.Value())
			if database == "" {
				c.ErrorMessage = "Database name or path is required"
				return nil, false, nil
			}

			secretRefText := strings.TrimSpace(c.SecretRefInput.Value())
			var secretRef *string
			if secretRefText != "" {
				// INVARIANT D-33: Secret references only. Raw passwords rejected.
				if !strings.HasPrefix(secretRefText, "env:") && !strings.HasPrefix(secretRefText, "keyring:") {
					c.ErrorMessage = "Secret must be a reference starting with 'env:' or 'keyring:' (D-33). Raw secrets are forbidden."
					return nil, false, nil
				}
				secretRef = &secretRefText
			}

			cfg := &ConnectionConfig{
				Engine:       engine,
				Database:     database,
				SecretRef:    secretRef,
				ConnectionID: generateID("con"),
			}
			return cfg, true, nil
		}
	}

	var tiCmd tea.Cmd
	switch c.ActiveField {
	case 0:
		c.EngineInput, tiCmd = c.EngineInput.Update(msg)
	case 1:
		c.DatabaseInput, tiCmd = c.DatabaseInput.Update(msg)
	case 2:
		c.SecretRefInput, tiCmd = c.SecretRefInput.Update(msg)
	}

	return nil, false, tiCmd
}

func (c *ConnectionFormState) focusActive() {
	c.EngineInput.Blur()
	c.DatabaseInput.Blur()
	c.SecretRefInput.Blur()
	switch c.ActiveField {
	case 0:
		c.EngineInput.Focus()
	case 1:
		c.DatabaseInput.Focus()
	case 2:
		c.SecretRefInput.Focus()
	}
}

// Render formats the connection form dialog.
func (c *ConnectionFormState) Render(width int) string {
	if width <= 0 {
		width = 80
	}
	border := strings.Repeat("-", width-4)
	var b strings.Builder

	b.WriteString("+" + border + "+\n")
	b.WriteString("| DATABASE CONNECTION SETUP (D-33, D-168) \n")
	b.WriteString("+" + border + "+\n")

	cursorE, cursorD, cursorS := "  ", "  ", "  "
	switch c.ActiveField {
	case 0:
		cursorE = "> "
	case 1:
		cursorD = "> "
	case 2:
		cursorS = "> "
	}

	b.WriteString(fmt.Sprintf("%sEngine:    %s\n", cursorE, c.EngineInput.View()))
	b.WriteString(fmt.Sprintf("%sDatabase:  %s\n", cursorD, c.DatabaseInput.View()))
	b.WriteString(fmt.Sprintf("%sSecret:    %s\n", cursorS, c.SecretRefInput.View()))

	if c.ErrorMessage != "" {
		b.WriteString(fmt.Sprintf("\n  [!] %s\n", c.ErrorMessage))
	}

	b.WriteString("\n  Note: Client stores zero credentials. Secret values must be env:VAR or keyring:NAME.\n")
	b.WriteString("+" + border + "+\n")
	b.WriteString("  (tab/up/down: switch field | enter: connect | esc: cancel)\n")
	b.WriteString("+" + border + "+\n")

	return b.String()
}

func sendSwitchConnectionCmd(sess session.Session, connectionID string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.SwitchConnectionFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "switch_connection",
			ConnectionID:  connectionID,
		}
		_ = sess.Send(frame)
		return nil
	}
}

// ValidateZeroSecretFields verifies that no plaintext secret is present in connection config or frames (D-33).
func ValidateZeroSecretFields(cfg *ConnectionConfig) error {
	if cfg.SecretRef != nil {
		val := *cfg.SecretRef
		if !strings.HasPrefix(val, "env:") && !strings.HasPrefix(val, "keyring:") {
			return errors.New("forbidden plaintext secret detected: SecretRef must use env: or keyring:")
		}
	}
	return nil
}

// ExportRequest holds the query and output filename confirmed in the export dialog.
type ExportRequest struct {
	Query    string
	Filename string
}

// ExportDialogState manages the interactive pop-up dialog asking which query to export to CSV (Packet 9.7, D-99).
type ExportDialogState struct {
	QueryInput   textinput.Model
	FileInput    textinput.Model
	ActiveField  int // 0: Query, 1: Filename
	ErrorMessage string
}

// NewExportDialogState creates an initialized export query dialog.
func NewExportDialogState(defaultQuery, defaultFilename string) *ExportDialogState {
	if defaultFilename == "" {
		defaultFilename = "export.csv"
	}

	qInput := textinput.New()
	qInput.Placeholder = "SELECT query to export (e.g. SELECT * FROM users)..."
	qInput.CharLimit = 1000
	qInput.SetWidth(60)
	if defaultQuery != "" {
		qInput.SetValue(defaultQuery)
	}
	qInput.Focus()

	fInput := textinput.New()
	fInput.Placeholder = "export.csv (relative filename inside exports/)"
	fInput.CharLimit = 100
	fInput.SetWidth(30)
	fInput.SetValue(defaultFilename)

	return &ExportDialogState{
		QueryInput:  qInput,
		FileInput:   fInput,
		ActiveField: 0,
	}
}

// Update handles navigation and text entry across export dialog fields.
func (e *ExportDialogState) Update(msg tea.Msg) (req *ExportRequest, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return nil, true, nil

		case "tab", "down":
			e.ActiveField = (e.ActiveField + 1) % 2
			e.focusActive()
			return nil, false, nil

		case "shift+tab", "up":
			e.ActiveField = (e.ActiveField + 1) % 2
			e.focusActive()
			return nil, false, nil

		case "enter":
			query := strings.TrimSpace(e.QueryInput.Value())
			if query == "" {
				e.ErrorMessage = "Query is required to export (must be a SELECT statement)"
				return nil, false, nil
			}

			filename := strings.TrimSpace(e.FileInput.Value())
			if filename == "" {
				filename = "export.csv"
			}
			if !strings.HasSuffix(strings.ToLower(filename), ".csv") && !strings.HasSuffix(strings.ToLower(filename), ".json") {
				filename += ".csv"
			}

			return &ExportRequest{
				Query:    query,
				Filename: filename,
			}, true, nil
		}
	}

	var tiCmd tea.Cmd
	switch e.ActiveField {
	case 0:
		e.QueryInput, tiCmd = e.QueryInput.Update(msg)
	case 1:
		e.FileInput, tiCmd = e.FileInput.Update(msg)
	}

	return nil, false, tiCmd
}

func (e *ExportDialogState) focusActive() {
	e.QueryInput.Blur()
	e.FileInput.Blur()
	switch e.ActiveField {
	case 0:
		e.QueryInput.Focus()
	case 1:
		e.FileInput.Focus()
	}
}

// Render formats the export query popup dialog with restrained styling.
func (e *ExportDialogState) Render(width int) string {
	if width <= 0 {
		width = 80
	}
	border := strings.Repeat("-", width-4)
	var b strings.Builder

	b.WriteString("+" + border + "+\n")
	b.WriteString("| EXPORT QUERY TO CSV (Packet 9.7, D-99) \n")
	b.WriteString("+" + border + "+\n")

	cursorQ, cursorF := "  ", "  "
	switch e.ActiveField {
	case 0:
		cursorQ = "> "
	case 1:
		cursorF = "> "
	}

	b.WriteString(fmt.Sprintf("%sQuery:    %s\n", cursorQ, e.QueryInput.View()))
	b.WriteString(fmt.Sprintf("%sFilename: %s\n", cursorF, e.FileInput.View()))

	if e.ErrorMessage != "" {
		b.WriteString(fmt.Sprintf("\n  [!] %s\n", e.ErrorMessage))
	}

	b.WriteString("\n  Note: Safe export neutralizes formula cells, redacts sensitive columns,\n")
	b.WriteString("  and saves exclusively under user exports directory.\n")
	b.WriteString("+" + border + "+\n")
	b.WriteString("  (tab/up/down: switch field | enter: export | esc: cancel)\n")
	b.WriteString("+" + border + "+\n")

	return b.String()
}

