package app

import (
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// ApprovalState tracks an in-flight operator approval challenge (D-168, D-100).
type ApprovalState struct {
	ChallengeID               string
	TurnID                    string
	StepID                    string
	StatementSQL              string
	RiskClass                 string
	Targets                   []string
	MaskedParameters          map[string]any
	UndoAvailable             bool
	UndoReason                string
	VerificationPlan          string
	RequiresTypedConfirmation bool
	ExpectedConfirmationText  string

	// UI interaction state
	Choice       string // "deny" (default!) or "approve"
	TypedInput   textinput.Model
	ErrorMessage string
}

// NewApprovalState initializes an approval challenge adhering strictly to non-coercive defaults.
func NewApprovalState(f *protocol.ApprovalRequestFrame) *ApprovalState {
	ti := textinput.New()
	ti.Placeholder = "Type confirmation text to approve..."
	ti.CharLimit = 100
	ti.SetWidth(40)

	expected := ""
	if f.ExpectedConfirmationText != nil {
		expected = *f.ExpectedConfirmationText
	}
	undoReason := ""
	if f.UndoReason != nil {
		undoReason = *f.UndoReason
	}

	if f.RequiresTypedConfirmation {
		ti.Focus()
	}

	return &ApprovalState{
		ChallengeID:               f.ChallengeID,
		TurnID:                    f.TurnID,
		StepID:                    f.StepID,
		StatementSQL:              f.StatementSQL,
		RiskClass:                 f.RiskClass,
		Targets:                   f.Targets,
		MaskedParameters:          f.MaskedParameters,
		UndoAvailable:             f.UndoAvailable,
		UndoReason:                undoReason,
		VerificationPlan:          f.VerificationPlan,
		RequiresTypedConfirmation: f.RequiresTypedConfirmation,
		ExpectedConfirmationText:  expected,
		Choice:                    "deny", // ALWAYS DEFAULT TO DENY (NON-COERCIVE)
		TypedInput:                ti,
	}
}

// Update handles keyboard navigation and confirmation entry in the approval dialog.
func (a *ApprovalState) Update(msg tea.Msg) (*ApprovalResult, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc", "n", "N":
			// Deny immediately (safe default)
			return &ApprovalResult{
				Approved: false,
			}, nil

		case "tab", "left", "right":
			if a.Choice == "deny" {
				a.Choice = "approve"
			} else {
				a.Choice = "deny"
			}
			return nil, nil

		case "enter":
			if a.Choice == "deny" {
				return &ApprovalResult{
					Approved: false,
				}, nil
			}

			// User chose "approve"
			if a.RequiresTypedConfirmation {
				typed := strings.TrimSpace(a.TypedInput.Value())
				if typed == "" {
					a.ErrorMessage = fmt.Sprintf("Typed confirmation required. Expected: %q", a.ExpectedConfirmationText)
					return nil, nil
				}
				if a.ExpectedConfirmationText != "" && typed != a.ExpectedConfirmationText {
					a.ErrorMessage = fmt.Sprintf("Confirmation text mismatch. Expected: %q", a.ExpectedConfirmationText)
					return nil, nil
				}
				return &ApprovalResult{
					Approved:          true,
					TypedConfirmation: &typed,
				}, nil
			}

			// Non-destructive approval without typed confirmation
			return &ApprovalResult{
				Approved: true,
			}, nil
		}
	}

	// Forward other keystrokes to textinput if typed confirmation is required
	if a.RequiresTypedConfirmation {
		var cmd tea.Cmd
		a.TypedInput, cmd = a.TypedInput.Update(msg)
		return nil, cmd
	}

	return nil, nil
}

// ApprovalResult represents the user's decision to be dispatched to core.
type ApprovalResult struct {
	Approved          bool
	TypedConfirmation *string
}

// Render renders the approval modal dialog adhering to restrained styling rules.
func (a *ApprovalState) Render(width int) string {
	if width <= 0 {
		width = 80
	}

	border := strings.Repeat("-", width-4)
	var b strings.Builder

	b.WriteString("+" + border + "+\n")
	b.WriteString("| [APPROVAL REQUIRED - HUMAN OPERATOR GATE] \n")
	b.WriteString("+" + border + "+\n")

	b.WriteString(fmt.Sprintf("  Action:    %s\n", a.StatementSQL))
	b.WriteString(fmt.Sprintf("  Risk:      %s\n", strings.ToUpper(a.RiskClass)))
	b.WriteString(fmt.Sprintf("  Targets:   %s\n", strings.Join(a.Targets, ", ")))

	if len(a.MaskedParameters) > 0 {
		b.WriteString(fmt.Sprintf("  Params:    %v\n", a.MaskedParameters))
	}

	if a.UndoAvailable {
		b.WriteString("  Undo / Rollback: Available (transactional rollback)\n")
	} else {
		reason := a.UndoReason
		if reason == "" {
			reason = "DDL / irreversible action"
		}
		b.WriteString(fmt.Sprintf("  Undo / Rollback: UNAVAILABLE (%s)\n", reason))
	}

	b.WriteString(fmt.Sprintf("  Verify:    %s\n", a.VerificationPlan))

	if a.RequiresTypedConfirmation {
		b.WriteString("\n")
		b.WriteString(fmt.Sprintf("  Confirmation Token Required: %q\n", a.ExpectedConfirmationText))
		b.WriteString(fmt.Sprintf("  Type confirmation: %s\n", a.TypedInput.View()))
	}

	if a.ErrorMessage != "" {
		b.WriteString(fmt.Sprintf("\n  [!] %s\n", a.ErrorMessage))
	}

	b.WriteString("\n  Choice: ")
	if a.Choice == "deny" {
		b.WriteString(">> [ DENY ] <<      [ Approve ]\n")
	} else {
		b.WriteString("   [ Deny ]      >> [ APPROVE ] <<\n")
	}

	b.WriteString("\n  (tab/left/right: toggle choice | enter: confirm | esc/n: deny)\n")
	b.WriteString("+" + border + "+\n")

	return b.String()
}

func sendApprovalResponseCmd(sess session.Session, requestID, challengeID string, approved bool, typed *string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.ApprovalResponseFrame{
			SchemaVersion:     protocol.ProtocolVersion,
			FrameID:           generateID("frm"),
			Type:              "approval_response",
			RequestID:         requestID,
			ChallengeID:       challengeID,
			Approved:          approved,
			TypedConfirmation: typed,
		}
		_ = sess.Send(frame)
		return nil
	}
}
