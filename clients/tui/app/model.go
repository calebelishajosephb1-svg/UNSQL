package app

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"strings"
	"time"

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

// Outcome values for turns.
const (
	OutcomeSuccess   = "SUCCESS"
	OutcomeFailed    = "FAILED"
	OutcomeCancelled = "CANCELLED"
	OutcomeUnknown   = "UNKNOWN"
)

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
	Mode          string
	AccessLevel   string
	ActiveModel   string

	// Turn and in-flight tracking
	InFlightTurn          bool
	ActiveTurnID          string
	CancellationRequested bool
	CtrlCPressedOnce      bool

	// Outcomes (D-168)
	LastOutcome    string
	OutcomeMessage string

	// Event and transcript log
	Events []string

	// Viewport dimensions
	Width  int
	Height int

	// Termination
	Done bool
}

// New creates an initialized Model bound to a session bridge.
func New(sess session.Session) Model {
	return Model{
		Sess:         sess,
		State:        StateConnecting,
		DatabaseName: "(none)",
		Mode:         "plan",
		AccessLevel:  "read_only",
		ActiveModel:  "(default)",
		Width:        80,
		Height:       24,
	}
}

// Init begins the handshake command and starts listening for core frames.
func (m Model) Init() tea.Cmd {
	return tea.Batch(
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
			ClientVersion: "0.1.0",
		}
		_ = sess.Send(hello)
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
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.Width = msg.Width
		m.Height = msg.Height
		return m, nil

	case tea.KeyPressMsg:
		keyStr := msg.String()
		switch keyStr {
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

		case "q":
			if !m.InFlightTurn {
				m.Done = true
				return m, tea.Quit
			}
		default:
			// Reset double ctrl+c trigger on other inputs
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
			// Never report success or retry automatically.
			m.LastOutcome = OutcomeUnknown
			m.OutcomeMessage = "[UNKNOWN OUTCOME] Core process terminated during execution. No retry attempted (D-168)."
			m.Events = append(m.Events, "[UNKNOWN OUTCOME] Core process terminated during in-flight turn.")
			m.InFlightTurn = false
		} else {
			if m.OutcomeMessage == "" {
				m.OutcomeMessage = "[DISCONNECTED] Core session closed."
			}
		}
		return m, nil
	}

	return m, nil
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
		m.AccessLevel = f.AccessLevel

	case *protocol.StatusFrame:
		m.ConnectionID = f.ConnectionID
		m.DatabaseName = f.DatabaseName
		m.Mode = f.Mode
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

	case *protocol.EventFrame:
		formatted := formatEvent(f)
		if formatted != "" {
			m.Events = append(m.Events, formatted)
		}
		if f.EventType == "turn_completed" {
			m.InFlightTurn = false
			m.ActiveTurnID = ""
			m.State = StateConnected
			m.LastOutcome = OutcomeSuccess
			m.CancellationRequested = false
			m.CtrlCPressedOnce = false
			m.OutcomeMessage = "[turn completed successfully]"
		}

	case *protocol.ApprovalRequestFrame:
		m.State = StateAwaitingApproval
		m.Events = append(m.Events, fmt.Sprintf("[APPROVAL REQUIRED] %s (risk: %s)", f.StatementSQL, f.RiskClass))

	case *protocol.ClarificationRequestFrame:
		m.Events = append(m.Events, fmt.Sprintf("[CLARIFICATION NEEDED] %s", f.QuestionText))

	case *protocol.ErrorFrame:
		m.Events = append(m.Events, fmt.Sprintf("[ERROR: %s] %s", f.Code, f.Message))
	}
}

func formatEvent(ev *protocol.EventFrame) string {
	switch ev.EventType {
	case "turn_started":
		turnID, _ := ev.Payload["turn_id"].(string)
		return fmt.Sprintf("[TURN STARTED: %s]", turnID)
	case "turn_completed":
		turnID, _ := ev.Payload["turn_id"].(string)
		return fmt.Sprintf("[TURN COMPLETED: %s]", turnID)
	case "plan_generated":
		if summary, ok := ev.Payload["summary"].(string); ok {
			return fmt.Sprintf("[PLAN] %s", summary)
		}
		return "[PLAN GENERATED]"
	case "step_started":
		if desc, ok := ev.Payload["description"].(string); ok {
			return fmt.Sprintf("-> %s", desc)
		}
		return "-> Executing step..."
	case "step_completed":
		if summary, ok := ev.Payload["summary"].(string); ok {
			return fmt.Sprintf("OK %s", summary)
		}
		return "OK Step completed."
	default:
		if strings.TrimSpace(ev.EventType) == "" {
			return ""
		}
		return fmt.Sprintf("[%s]", ev.EventType)
	}
}
