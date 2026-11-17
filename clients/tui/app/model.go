package app

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"strings"
	"time"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// State represents the high-level connection and turn lifecycle state.
type State int

const (
	StateConnecting State = iota
	StateConnected
	StateInFlight
	StateAwaitingApproval
	StateDisconnected
)

// Stage represents the two-stage TUI lifecycle (HOMESCREEN.md and EXECUTION.md).
type Stage int

const (
	StageHome Stage = iota
	StageWorkstation
)

// FocusTarget determines keyboard routing (EXECUTION.md §5.1).
type FocusTarget int

const (
	FocusInput FocusTarget = iota
	FocusTable
	FocusInspector
)

// Outcome values for turns (Packet 10.10).
const (
	OutcomeSuccess   = "SUCCESS"
	OutcomePartial   = "PARTIAL"
	OutcomeFailed    = "FAILED"
	OutcomeRepairing = "REPAIRING"
	OutcomeCancelled = "CANCELLED"
	OutcomeUnknown   = "UNKNOWN"
)

// CardType classifies visual transcript cards.
type CardType int

const (
	CardEvent CardType = iota
	CardPlan
	CardTable
	CardDiff
	CardSourceDiff
	CardUserInput
	CardAIResponse
)

// Card represents a structured, optionally expandable card in the transcript.
type Card struct {
	ID          string
	Type        CardType
	Header      string
	Summary     string
	Details     string
	Expanded    bool
	IsClarify   bool
	Columns     []string
	Rows        [][]string
	TotalRows   int
	TableOffset int
	Additions   []string
	Deletions   []string
}

// PlanStep represents a single step within a multi-step execution plan.
type PlanStep struct {
	Index       int    `json:"index"`
	Description string `json:"description"`
	Status      string `json:"status"` // "PENDING", "RUNNING", "DONE", "FAILED"
}

// CoreFrameMsg wraps an incoming frame from the core stdio session.
type CoreFrameMsg struct {
	Frame protocol.CoreFrame
}

// CoreDisconnectedMsg is sent when the core session closes or child process dies.
type CoreDisconnectedMsg struct {
	Err error
}

// Model is the Bubble Tea model managing client state without blocking I/O.
type Model struct {
	Sess session.Session

	State         State
	HandshakeDone bool
	ServerVersion string
	SessionID     string
	ConnectionID  string
	DatabaseName  string
	DatabaseUser  string
	EngineName    string
	Mode          string // Two-axis: Workflow axis ("plan" vs "build")
	AccessLevel   string // Two-axis: Safety axis ("read-only (policy)" vs "unrestricted")
	ActiveModel   string

	// Turn and in-flight tracking
	InFlightTurn          bool
	ActiveTurnID          string
	CancellationRequested bool
	CtrlCPressedOnce      bool

	// Outcomes (D-168)
	LastOutcome    string
	OutcomeMessage string

	// Transcript and structured cards
	Cards                          []Card
	SelectedCard                   int
	ActivePlan                     []PlanStep
	PendingApproval                *ApprovalState
	ActiveModelPicker              *ModelPickerState
	ActiveConnectionForm           *ConnectionFormState
	ActiveExportDialog             *ExportDialogState
	ActiveClarification            *ClarificationState
	PendingClarificationQuestionID string
	CommandPopoverIndex            int

	// Text input component
	Input textinput.Model

	// Viewport dimensions
	Width  int
	Height int

	// Two-Stage Lifecycle & Dual-Focus Engine
	Stage           Stage
	Focus           FocusTarget
	Grid            GridModel
	LastPrompt      string
	LastSQL         string
	ThoughtTrace    string
	ThoughtDetails  []string
	ThoughtExpanded bool

	// Termination
	Done bool
}

// New creates an initialized Model bound to a session bridge.
func New(sess session.Session) Model {
	ti := textinput.New()
	ti.Prompt = ""
	ti.Placeholder = "Ask anything or run SQL... \"Show top customers\""
	ti.Focus()
	ti.CharLimit = 2000
	ti.SetWidth(70)

	return Model{
		Sess:         sess,
		State:        StateConnecting,
		Stage:        StageHome,
		Focus:        FocusInput,
		Grid:         NewGridModel(nil, nil, "plan"),
		DatabaseName: "ecommerce_prod",
		DatabaseUser: "unsql_admin",
		EngineName:   "postgres",
		Mode:         "plan",
		AccessLevel:  "read-only (policy)",
		ActiveModel:  "nvidia/nemotron-3-ultra",
		Input:        ti,
		SelectedCard: -1,
		Width:        92,
		Height:       28,
	}
}

// Init begins the handshake command and starts listening for core frames.
func (m Model) Init() tea.Cmd {
	return tea.Batch(
		textinput.Blink,
		sendClientHelloCmd(m.Sess),
		waitForFrameCmd(m.Sess.Incoming()),
	)
}

func sendClientHelloCmd(sess session.Session) tea.Cmd {
	return func() tea.Msg {
		hello := &protocol.ClientHelloFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "hello",
			ClientName:    "unsql-tui",
			ClientVersion: "0.2.0",
		}
		_ = sess.Send(hello)
		return nil
	}
}

func sendSubmitCmd(sess session.Session, requestID string, prompt string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.SubmitRequestFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "submit_request",
			RequestID:     requestID,
			Prompt:        prompt,
		}
		_ = sess.Send(frame)
		return nil
	}
}

func sendCancelCmd(sess session.Session, requestID string) tea.Cmd {
	return func() tea.Msg {
		cancel := &protocol.CancelFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "cancel",
			RequestID:     requestID,
		}
		_ = sess.Send(cancel)
		return nil
	}
}

func sendCommandCmd(sess session.Session, commandLine string) tea.Cmd {
	return func() tea.Msg {
		cmdFrame := &protocol.CommandFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "command",
			CommandLine:   commandLine,
		}
		_ = sess.Send(cmdFrame)
		return nil
	}
}

func sendClarificationResponseCmd(sess session.Session, requestID, questionID, answer string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.ClarificationResponseFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "clarification_response",
			RequestID:     requestID,
			QuestionID:    questionID,
			Answer:        answer,
		}
		_ = sess.Send(frame)
		return nil
	}
}

func waitForFrameCmd(incoming <-chan protocol.CoreFrame) tea.Cmd {
	return func() tea.Msg {
		frame, ok := <-incoming
		if !ok {
			return CoreDisconnectedMsg{}
		}
		return CoreFrameMsg{Frame: frame}
	}
}

func generateID(prefix string) string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return fmt.Sprintf("%s_%s%d", prefix, hex.EncodeToString(b), time.Now().UnixNano()%10000)
}

// Update handles state transitions purely without performing any blocking I/O.
func (m Model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	var cmds []tea.Cmd

	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.Width = msg.Width
		m.Height = msg.Height
		w := msg.Width - 14
		if w < 20 {
			w = 20
		}
		m.Input.SetWidth(w)
		return m, nil

	case tea.KeyPressMsg:
		// 1. Model Picker Modal
		if m.ActiveModelPicker != nil {
			if msg.String() == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			selectedModel, closed, cmd := m.ActiveModelPicker.Update(msg)
			if selectedModel != "" {
				m.ActiveModel = selectedModel
				if m.Stage == StageWorkstation || len(m.Cards) > 0 {
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[MODEL SWITCHED]",
						Summary: fmt.Sprintf("Active model switched to %s (connection and session state preserved)", selectedModel),
					})
					m.SelectedCard = len(m.Cards) - 1
				}
				m.ActiveModelPicker = nil
				return m, sendSwitchModelCmd(m.Sess, selectedModel)
			}
			if closed {
				m.ActiveModelPicker = nil
				return m, nil
			}
			return m, cmd
		}

		// 2. Database Connection Setup Modal
		if m.ActiveConnectionForm != nil {
			if msg.String() == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			cfg, closed, cmd := m.ActiveConnectionForm.Update(msg)
			if cfg != nil {
				m.EngineName = cfg.Engine
				m.DatabaseName = cfg.Database
				if m.Stage == StageWorkstation || len(m.Cards) > 0 {
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[CONNECTION SWITCHED]",
						Summary: fmt.Sprintf("Connecting to %s (%s)", cfg.Database, cfg.Engine),
					})
					m.SelectedCard = len(m.Cards) - 1
				}
				m.ActiveConnectionForm = nil
				return m, sendSwitchConnectionCmd(m.Sess, cfg.ConnectionID)
			}
			if closed {
				m.ActiveConnectionForm = nil
				return m, nil
			}
			return m, cmd
		}

		// 3. Export Query to CSV Modal
		if m.ActiveExportDialog != nil {
			if msg.String() == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			req, closed, cmd := m.ActiveExportDialog.Update(msg)
			if req != nil {
				m.ActiveExportDialog = nil
				m.Stage = StageWorkstation
				cmdStr := fmt.Sprintf("/export %s %s", req.Filename, req.Query)
				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardUserInput,
					Header:  "> " + cmdStr,
					Summary: fmt.Sprintf("Exporting query to %s", req.Filename),
				})
				m.SelectedCard = len(m.Cards) - 1
				m.InFlightTurn = true
				m.ActiveTurnID = generateID("turn")
				m.OutcomeMessage = ""
				return m, sendCommandCmd(m.Sess, cmdStr)
			}
			if closed {
				m.ActiveExportDialog = nil
				return m, nil
			}
			return m, cmd
		}

		// 4. Clarification Modal (Packet 10.13(e),(f))
		if m.ActiveClarification != nil {
			if msg.String() == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			chosen, closed, cmd := m.ActiveClarification.Update(msg)
			if chosen != "" {
				questionID := m.ActiveClarification.QuestionID
				turnID := m.ActiveClarification.TurnID
				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardUserInput,
					Header:  "> " + chosen,
					Summary: chosen,
				})
				m.SelectedCard = len(m.Cards) - 1
				m.ActiveClarification = nil
				return m, sendClarificationResponseCmd(m.Sess, turnID, questionID, chosen)
			}
			if closed {
				m.ActiveClarification = nil
				return m, nil
			}
			return m, cmd
		}

		// 5. Operator Approval Gate Modal (D-168, D-100)
		if m.State == StateAwaitingApproval && m.PendingApproval != nil {
			if msg.String() == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			res, cmd := m.PendingApproval.Update(msg)
			if res != nil {
				challengeID := m.PendingApproval.ChallengeID
				stmt := m.PendingApproval.StatementSQL
				approved := res.Approved
				typed := res.TypedConfirmation

				header := "[APPROVAL GRANTED]"
				summary := fmt.Sprintf("Operator approved action %s", stmt)
				if !approved {
					header = "[APPROVAL DENIED]"
					summary = fmt.Sprintf("Operator denied action %s", stmt)
				}
				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardEvent,
					Header:  header,
					Summary: summary,
				})
				m.SelectedCard = len(m.Cards) - 1
				m.PendingApproval = nil
				m.State = StateInFlight

				return m, sendApprovalResponseCmd(m.Sess, m.ActiveTurnID, challengeID, approved, typed)
			}
			return m, cmd
		}

		// 6. Focus Engine: Record Inspector Modal (EXECUTION.md §5.1)
		if m.Focus == FocusInspector {
			switch msg.String() {
			case "esc", "q":
				m.Focus = FocusTable
				return m, nil
			case "up", "k":
				m.Grid.CursorUp()
				return m, nil
			case "down", "j":
				m.Grid.CursorDown()
				return m, nil
			case "ctrl+c":
				m.Done = true
				return m, tea.Quit
			}
			return m, nil
		}

		// 7. Focus Engine: 2D Data Grid Navigation (EXECUTION.md §5.1, §5.2)
		if m.Focus == FocusTable {
			switch msg.String() {
			case "esc", "i":
				m.Focus = FocusInput
				m.Grid.HasFocus = false
				return m, nil
			case "enter":
				if m.Grid.TotalRows() > 0 {
					m.Focus = FocusInspector
				}
				return m, nil
			case "up", "k":
				m.Grid.CursorUp()
				return m, nil
			case "down", "j":
				m.Grid.CursorDown()
				return m, nil
			case "left", "h":
				m.Grid.PanLeft()
				return m, nil
			case "right", "l":
				m.Grid.PanRight()
				return m, nil
			case "pgup", "pageup", "ctrl+u":
				m.Grid.PageUp()
				return m, nil
			case "pgdown", "pagedown", "ctrl+d":
				m.Grid.PageDown()
				return m, nil
			case "home":
				m.Grid.Home()
				return m, nil
			case "end":
				m.Grid.End()
				return m, nil
			case "t":
				m.ThoughtExpanded = !m.ThoughtExpanded
				return m, nil
			case "x":
				m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
				return m, nil
			case "tab":
				if m.Mode == "plan" {
					m.Mode = "build"
				} else {
					m.Mode = "plan"
				}
				m.Grid.WorkflowMode = m.Mode
				return m, sendCommandCmd(m.Sess, "/mode "+m.Mode)
			case "ctrl+c":
				m.Done = true
				return m, tea.Quit
			}
			return m, nil
		}

		// 8. Anchored Slash Command Popover Navigation (when input starts with "/")
		currTrimmed := strings.TrimSpace(m.Input.Value())
		if strings.HasPrefix(currTrimmed, "/") && !strings.Contains(currTrimmed, " ") {
			matched := FilterSlashCommands(currTrimmed)
			if len(matched) > 0 {
				switch msg.String() {
				case "up":
					if m.CommandPopoverIndex > 0 {
						m.CommandPopoverIndex--
					} else {
						m.CommandPopoverIndex = len(matched) - 1
					}
					return m, nil
				case "down":
					if m.CommandPopoverIndex < len(matched)-1 {
						m.CommandPopoverIndex++
					} else {
						m.CommandPopoverIndex = 0
					}
					return m, nil
				case "tab":
					if m.CommandPopoverIndex >= 0 && m.CommandPopoverIndex < len(matched) {
						m.Input.SetValue(matched[m.CommandPopoverIndex].Command + " ")
						m.Input.CursorEnd()
						return m, nil
					}
				}
			}
		}

		keyStr := msg.String()
		switch keyStr {
		case "ctrl+m":
			m.ActiveModelPicker = NewModelPickerState(nil)
			return m, nil

		case "ctrl+o":
			m.ActiveConnectionForm = NewConnectionFormState(m.EngineName, m.DatabaseName)
			return m, nil

		case "ctrl+e":
			m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
			return m, nil

		case "t":
			if m.Input.Value() == "" && m.Stage == StageWorkstation {
				m.ThoughtExpanded = !m.ThoughtExpanded
				return m, nil
			}

		case "ctrl+c":
			if m.CtrlCPressedOnce {
				m.Done = true
				return m, tea.Quit
			}
			m.CtrlCPressedOnce = true
			if m.InFlightTurn {
				m.CancellationRequested = true
				m.OutcomeMessage = "[cancellation requested — press ctrl+c again to quit]"
				return m, sendCancelCmd(m.Sess, m.ActiveTurnID)
			}
			m.OutcomeMessage = "[press ctrl+c again or q to quit]"
			return m, nil

		case "tab":
			if m.Input.Value() == "" && !m.InFlightTurn && m.State != StateDisconnected {
				// Tab toggles workflow mode between "plan" and "build" (D-115, HOMESCREEN.md §5.1)
				if m.Mode == "plan" {
					m.Mode = "build"
				} else {
					m.Mode = "plan"
				}
				m.Grid.WorkflowMode = m.Mode
				if m.Stage == StageWorkstation || len(m.Cards) > 0 {
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[MODE TOGGLED]",
						Summary: fmt.Sprintf("Workflow mode set to %s (D-115)", m.Mode),
					})
					m.SelectedCard = len(m.Cards) - 1
				}
				return m, sendCommandCmd(m.Sess, "/mode "+m.Mode)
			}

		case "enter":
			inputVal := strings.TrimSpace(m.Input.Value())
			if inputVal != "" && !m.InFlightTurn && m.State != StateDisconnected {
				// If user typed a slash prefix and selected a command from popover without args
				if strings.HasPrefix(inputVal, "/") && !strings.Contains(inputVal, " ") {
					matched := FilterSlashCommands(inputVal)
					if len(matched) > 0 && m.CommandPopoverIndex > 0 && m.CommandPopoverIndex < len(matched) {
						inputVal = matched[m.CommandPopoverIndex].Command
					}
				}
				m.CommandPopoverIndex = 0
				m.Input.Reset()

				cleanLower := strings.ToLower(inputVal)
				bare := strings.TrimPrefix(cleanLower, "/")
				bare = strings.TrimPrefix(bare, ".")

				// Local /clear resets back to StageHome Launchpad
				if bare == "clear" {
					m.Stage = StageHome
					m.Cards = nil
					m.ActivePlan = nil
					m.Grid = NewGridModel(nil, nil, m.Mode)
					m.LastPrompt = ""
					m.LastSQL = ""
					m.OutcomeMessage = ""
					return m, nil
				}

				// Packet 10.13(g): Reserved commands that never reach the model
				switch {
				case bare == "exit" || bare == "quit":
					m.Done = true
					return m, tea.Quit

				case bare == "connect":
					m.ActiveConnectionForm = NewConnectionFormState(m.EngineName, m.DatabaseName)
					return m, nil

				case bare == "model" || bare == "models":
					m.ActiveModelPicker = NewModelPickerState(nil)
					return m, nil

				case bare == "export" || bare == "to_csv" || bare == "to-csv":
					m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
					return m, nil
				}

				// Transition to Stage 2: Post-Query Workstation
				m.Stage = StageWorkstation
				m.LastPrompt = inputVal

				cleanUpper := strings.ToUpper(inputVal)
				if strings.HasPrefix(cleanUpper, "SELECT") || strings.HasPrefix(cleanUpper, "WITH") ||
					strings.HasPrefix(cleanUpper, "INSERT") || strings.HasPrefix(cleanUpper, "UPDATE") ||
					strings.HasPrefix(cleanUpper, "DELETE") || strings.HasPrefix(cleanUpper, "CREATE") {
					m.LastSQL = inputVal
				}

				switch {
				case strings.HasPrefix(bare, "export ") || strings.HasPrefix(bare, "to_csv ") || strings.HasPrefix(bare, "to-csv "):
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: "export (exporting query results)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, inputVal)

				case bare == "disconnect":
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[DISCONNECT]",
						Summary: "Disconnected active connection. Database set to (none).",
					})
					m.DatabaseName = "(none)"
					m.ConnectionID = ""
					m.SelectedCard = len(m.Cards) - 1
					m.OutcomeMessage = "anything else?"
					return m, sendCommandCmd(m.Sess, "/disconnect")

				case strings.HasPrefix(bare, "set apikey") || strings.HasPrefix(bare, "set api-key"):
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[RESERVED: SET APIKEY]",
						Summary: "API keys are configured via environment variables or keyring references (D-33). Raw secrets are never accepted in the client. Use Ctrl+M or /model to select models.",
					})
					m.SelectedCard = len(m.Cards) - 1
					m.OutcomeMessage = "anything else?"
					return m, nil

				case bare == "list":
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> list",
						Summary: "list (reserved: introspecting tables)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, "/tables")

				case bare == "functions":
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> functions",
						Summary: "functions (reserved: introspecting routines)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, "/routines")
				}

				// If there is an active conversational clarification prompt without options (Packet 10.13(e))
				if m.PendingClarificationQuestionID != "" {
					qID := m.PendingClarificationQuestionID
					m.PendingClarificationQuestionID = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: inputVal,
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendClarificationResponseCmd(m.Sess, m.ActiveTurnID, qID, inputVal)
				}

				// If command starts with '/' or '.', send as CommandFrame with zero client business logic (D-128, Packet 10.11)
				if strings.HasPrefix(inputVal, "/") || strings.HasPrefix(inputVal, ".") {
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.CtrlCPressedOnce = false
					m.CancellationRequested = false

					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: inputVal,
					})
					m.SelectedCard = len(m.Cards) - 1

					return m, sendCommandCmd(m.Sess, inputVal)
				}

				m.InFlightTurn = true
				m.ActiveTurnID = generateID("turn")
				m.OutcomeMessage = ""
				m.CtrlCPressedOnce = false
				m.CancellationRequested = false

				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardUserInput,
					Header:  "> " + inputVal,
					Summary: inputVal,
				})
				m.SelectedCard = len(m.Cards) - 1

				return m, sendSubmitCmd(m.Sess, m.ActiveTurnID, inputVal)
			}

			// If input is empty and a card is selected, toggle expansion
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				m.Cards[m.SelectedCard].Expanded = !m.Cards[m.SelectedCard].Expanded
				return m, nil
			}

		case "up":
			if m.Input.Value() == "" && m.Grid.TotalRows() > 0 {
				m.Focus = FocusTable
				m.Grid.HasFocus = true
				return m, nil
			}
			if m.Input.Value() == "" && len(m.Cards) > 0 {
				if m.SelectedCard > 0 {
					m.SelectedCard--
				} else if m.SelectedCard == -1 {
					m.SelectedCard = len(m.Cards) - 1
				}
				return m, nil
			}

		case "down":
			if m.Input.Value() == "" && len(m.Cards) > 0 {
				if m.SelectedCard < len(m.Cards)-1 {
					m.SelectedCard++
				}
				return m, nil
			}

		case "pgup", "pageup", "page_up":
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable && c.Expanded {
					c.TableOffset -= 10
					if c.TableOffset < 0 {
						c.TableOffset = 0
					}
					return m, nil
				}
			}

		case "pgdown", "pagedown", "page_down":
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable && c.Expanded {
					maxOffset := c.TotalRows - 1
					if maxOffset < 0 {
						maxOffset = 0
					}
					c.TableOffset += 10
					if c.TableOffset > maxOffset {
						c.TableOffset = maxOffset
					}
					return m, nil
				}
			}

		case "home":
			if m.Input.Value() == "" && m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable {
					c.TableOffset = 0
					return m, nil
				}
			}

		case "end":
			if m.Input.Value() == "" && m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable {
					offset := c.TotalRows - 10
					if offset < 0 {
						offset = 0
					}
					c.TableOffset = offset
					return m, nil
				}
			}

		case "q":
			if !m.InFlightTurn && m.Input.Value() == "" {
				m.Done = true
				return m, tea.Quit
			}

		case "esc":
			if m.SelectedCard >= 0 {
				m.SelectedCard = -1
				return m, nil
			}
			m.CommandPopoverIndex = 0
			m.Input.Reset()
			return m, nil

		default:
			if m.CtrlCPressedOnce && !m.CancellationRequested {
				m.CtrlCPressedOnce = false
				m.OutcomeMessage = ""
			}
		}

	case CoreFrameMsg:
		if msg.Frame == nil {
			return m, waitForFrameCmd(m.Sess.Incoming())
		}
		m.handleCoreFrame(msg.Frame)
		return m, waitForFrameCmd(m.Sess.Incoming())

	case CoreDisconnectedMsg:
		m.State = StateDisconnected
		if m.InFlightTurn {
			// CRITICAL INVARIANT (D-168): Core death during mutation/query is an unknown outcome.
			m.LastOutcome = OutcomeUnknown
			m.OutcomeMessage = "[UNKNOWN OUTCOME] Core process terminated during execution. No retry attempted (D-168)."
			m.Cards = append(m.Cards, Card{
				ID:      generateID("crd"),
				Type:    CardEvent,
				Header:  "[UNKNOWN OUTCOME] Core terminated during turn",
				Summary: "Process exited before execution finished. Outcome is unknown; no automatic retry will occur.",
			})
			m.InFlightTurn = false
		} else {
			if m.OutcomeMessage == "" {
				m.OutcomeMessage = "[DISCONNECTED] Core session closed."
			}
		}
		return m, nil
	}

	// Update text input component
	var inputCmd tea.Cmd
	prevInput := m.Input.Value()
	m.Input, inputCmd = m.Input.Update(msg)
	if m.Input.Value() != prevInput {
		m.CommandPopoverIndex = 0
	}
	if inputCmd != nil {
		cmds = append(cmds, inputCmd)
	}

	return m, tea.Batch(cmds...)
}

func (m *Model) handleCoreFrame(frame protocol.CoreFrame) {
	switch f := frame.(type) {
	case *protocol.CoreHelloAckFrame:
		m.HandshakeDone = true
		m.State = StateConnected
		m.ServerVersion = f.ServerVersion
		m.SessionID = f.SessionID
		m.ConnectionID = f.ConnectionID
		m.DatabaseName = f.DatabaseName
		m.Mode = f.Mode
		m.Grid.WorkflowMode = f.Mode
		m.AccessLevel = f.AccessLevel

	case *protocol.StatusFrame:
		m.ConnectionID = f.ConnectionID
		m.DatabaseName = f.DatabaseName
		m.Mode = f.Mode
		m.Grid.WorkflowMode = f.Mode
		m.AccessLevel = f.AccessLevel
		m.ActiveModel = f.ActiveModel

		if f.ActiveTurnID != nil && *f.ActiveTurnID != "" {
			m.InFlightTurn = true
			m.ActiveTurnID = *f.ActiveTurnID
			m.State = StateInFlight
		} else {
			if m.InFlightTurn {
				m.InFlightTurn = false
				m.ActiveTurnID = ""
				m.CancellationRequested = false
				m.CtrlCPressedOnce = false
			}
			if m.State == StateInFlight {
				m.State = StateConnected
			}
		}

		if f.StepSummary != nil && *f.StepSummary != "" {
			summaryText := *f.StepSummary
			m.Cards = append(m.Cards, Card{
				ID:      generateID("crd"),
				Type:    CardEvent,
				Header:  "[STATUS]",
				Summary: summaryText,
			})
			if strings.Contains(summaryText, "Turn finished") {
				m.OutcomeMessage = "anything else?"
				m.InFlightTurn = false
			}
		}

	case *protocol.EventFrame:
		m.processEventFrame(f)

	case *protocol.ApprovalRequestFrame:
		m.State = StateAwaitingApproval
		m.Stage = StageWorkstation
		m.PendingApproval = NewApprovalState(f)
		if f.StatementSQL != "" {
			m.LastSQL = f.StatementSQL
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "[APPROVAL REQUIRED]",
			Summary: fmt.Sprintf("SQL: %s (risk: %s)", f.StatementSQL, f.RiskClass),
			Details: fmt.Sprintf("Targets: %v\nPlan: %s\nTyped confirmation: %v",
				f.Targets, f.VerificationPlan, f.RequiresTypedConfirmation),
		})

	case *protocol.ClarificationRequestFrame:
		m.Stage = StageWorkstation
		if len(f.Options) > 0 {
			m.ActiveClarification = NewClarificationState(f)
		} else {
			m.PendingClarificationQuestionID = f.QuestionID
		}
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardAIResponse,
			Header:    "[CLARIFY]",
			Summary:   f.QuestionText,
			IsClarify: true,
		})

	case *protocol.ErrorFrame:
		m.Stage = StageWorkstation
		m.LastOutcome = OutcomeFailed
		m.OutcomeMessage = fmt.Sprintf("[FAILED] %s", f.Message)
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  fmt.Sprintf("[ERROR: %s]", f.Code),
			Summary: f.Message,
		})
	}
}

func (m *Model) processEventFrame(f *protocol.EventFrame) {
	if sqlStr, ok := f.Payload["sql"].(string); ok && sqlStr != "" {
		m.LastSQL = sqlStr
	} else if stmtStr, ok := f.Payload["statement_sql"].(string); ok && stmtStr != "" {
		m.LastSQL = stmtStr
	}

	switch f.EventType {
	case "plan_generated":
		summary, _ := f.Payload["summary"].(string)
		var steps []PlanStep
		if rawSteps, ok := f.Payload["steps"].([]any); ok {
			for i, r := range rawSteps {
				desc := fmt.Sprintf("%v", r)
				steps = append(steps, PlanStep{
					Index:       i + 1,
					Description: desc,
					Status:      "PENDING",
				})
			}
		}
		m.ActivePlan = steps
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:       generateID("crd"),
			Type:     CardPlan,
			Header:   "[PLAN GENERATED]",
			Summary:  summary,
			Expanded: true,
		})

	case "step_started":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "RUNNING"
			}
		}
		desc, _ := f.Payload["description"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "-> Step Started",
			Summary: desc,
		})

	case "step_completed":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "DONE"
			}
		}
		summary, _ := f.Payload["summary"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "OK Step Completed",
			Summary: summary,
		})

	case "step_failed":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "FAILED"
			}
		}
		summary, _ := f.Payload["summary"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "FAIL Step Failed",
			Summary: summary,
		})

	case "repair_attempt", "repair_started":
		m.LastOutcome = OutcomeRepairing
		m.OutcomeMessage = "[REPAIRING] Attempting automated SQL repair..."
		summary, _ := f.Payload["summary"].(string)
		if summary == "" {
			summary = "Automated repair in progress"
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "[REPAIRING]",
			Summary: summary,
		})

	case "table_result", "query_result":
		var cols []string
		if rawCols, ok := f.Payload["columns"].([]any); ok {
			for _, c := range rawCols {
				cols = append(cols, fmt.Sprintf("%v", c))
			}
		}
		var rows [][]string
		if rawRows, ok := f.Payload["rows"].([]any); ok {
			for _, r := range rawRows {
				if rowSlice, ok := r.([]any); ok {
					var row []string
					for _, cell := range rowSlice {
						row = append(row, fmt.Sprintf("%v", cell))
					}
					rows = append(rows, row)
				}
			}
		}
		m.Grid = NewGridModel(cols, rows, m.Mode)
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardTable,
			Header:    "[QUERY RESULT]",
			Summary:   fmt.Sprintf("%d rows returned", len(rows)),
			Columns:   cols,
			Rows:      rows,
			TotalRows: len(rows),
			Expanded:  true,
		})
		m.SelectedCard = len(m.Cards) - 1

	case "schema_diff", "data_diff":
		var adds, dels []string
		if rawAdds, ok := f.Payload["additions"].([]any); ok {
			for _, a := range rawAdds {
				adds = append(adds, fmt.Sprintf("%v", a))
			}
		}
		if rawDels, ok := f.Payload["deletions"].([]any); ok {
			for _, d := range rawDels {
				dels = append(dels, fmt.Sprintf("%v", d))
			}
		}
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardDiff,
			Header:    "[DIFF]",
			Summary:   fmt.Sprintf("+%d / -%d changes", len(adds), len(dels)),
			Additions: adds,
			Deletions: dels,
			Expanded:  true,
		})

	case "source_diff":
		objectName, _ := f.Payload["object_name"].(string)
		if objectName == "" {
			objectName = "routine/view"
		}
		var adds, dels []string
		if rawAdds, ok := f.Payload["additions"].([]any); ok {
			for _, a := range rawAdds {
				adds = append(adds, fmt.Sprintf("%v", a))
			}
		}
		if rawDels, ok := f.Payload["deletions"].([]any); ok {
			for _, d := range rawDels {
				dels = append(dels, fmt.Sprintf("%v", d))
			}
		}
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardSourceDiff,
			Header:    fmt.Sprintf("[SOURCE DIFF: %s]", objectName),
			Summary:   fmt.Sprintf("+%d / -%d lines", len(adds), len(dels)),
			Additions: adds,
			Deletions: dels,
			Expanded:  true,
		})

	case "command_result":
		cmd, _ := f.Payload["command"].(string)
		success, _ := f.Payload["success"].(bool)
		output, _ := f.Payload["output"].(string)
		header := fmt.Sprintf("[OK: %s]", cmd)
		if !success {
			header = fmt.Sprintf("[FAILED: %s]", cmd)
		}
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  header,
			Summary: output,
			Details: output,
		})
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.OutcomeMessage = "anything else?"

	case "turn_completed":
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.State = StateConnected
		m.Stage = StageWorkstation
		hasFailedStep := false
		for _, s := range m.ActivePlan {
			if s.Status == "FAILED" {
				hasFailedStep = true
				break
			}
		}
		if hasFailedStep {
			m.LastOutcome = OutcomePartial
			m.OutcomeMessage = "[PARTIAL] Turn completed with failures. anything else?"
		} else if m.CancellationRequested {
			m.LastOutcome = OutcomeCancelled
			m.OutcomeMessage = "[CANCELLED] Operation cancelled by operator. anything else?"
		} else {
			m.LastOutcome = OutcomeSuccess
			m.OutcomeMessage = "anything else?"
		}
		m.CancellationRequested = false
		m.CtrlCPressedOnce = false

	default:
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  fmt.Sprintf("[%s]", f.EventType),
			Summary: fmt.Sprintf("%v", f.Payload),
		})
	}
}

// getLastSelectQuery scans card history backwards to find the most recent SELECT query.
func (m Model) getLastSelectQuery() string {
	if m.LastSQL != "" {
		upper := strings.ToUpper(strings.TrimSpace(m.LastSQL))
		if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
			return m.LastSQL
		}
	}
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimSpace(card.Header)
			txt = strings.TrimPrefix(txt, "> ")
			upper := strings.ToUpper(txt)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
				return txt
			}
		}
		if card.Type == CardTable && card.Details != "" {
			upper := strings.ToUpper(card.Details)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
				return card.Details
			}
		}
	}
	return ""
}
