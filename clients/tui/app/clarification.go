package app

import (
	"fmt"
	"strings"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
)

// ClarificationState manages interactive clarifying questions and arrow-key option selections (Packet 10.13(e),(f)).
type ClarificationState struct {
	QuestionID   string
	TurnID       string
	QuestionText string
	Options      []string
	Selected     int
}

// NewClarificationState initializes a clarification prompt from a core request frame.
func NewClarificationState(f *protocol.ClarificationRequestFrame) *ClarificationState {
	return &ClarificationState{
		QuestionID:   f.QuestionID,
		TurnID:       f.TurnID,
		QuestionText: f.QuestionText,
		Options:      f.Options,
		Selected:     0,
	}
}

// Update handles arrow-key navigation through options and Enter confirmation.
func (c *ClarificationState) Update(msg tea.Msg) (string, bool, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "up":
			if len(c.Options) > 0 && c.Selected > 0 {
				c.Selected--
			}
			return "", false, nil
		case "down":
			if len(c.Options) > 0 && c.Selected < len(c.Options)-1 {
				c.Selected++
			}
			return "", false, nil
		case "enter":
			if len(c.Options) > 0 && c.Selected >= 0 && c.Selected < len(c.Options) {
				return c.Options[c.Selected], true, nil
			}
		case "esc":
			return "", true, nil
		}
	}
	return "", false, nil
}

// Render renders the clarification prompt and arrow-key selection list adhering to restrained styling rules.
func (c *ClarificationState) Render(width int) string {
	if width <= 0 {
		width = 80
	}
	border := strings.Repeat("-", width-4)
	var b strings.Builder

	b.WriteString("+" + border + "+\n")
	b.WriteString("| [CLARIFICATION REQUIRED] \n")
	b.WriteString("+" + border + "+\n")
	b.WriteString(fmt.Sprintf("  %s\n\n", c.QuestionText))

	if len(c.Options) > 0 {
		b.WriteString("  Select resolution using Up/Down arrows and Enter:\n")
		for i, opt := range c.Options {
			cursor := "   "
			if i == c.Selected {
				cursor = ">> "
			}
			b.WriteString(fmt.Sprintf("%s[%d] %s\n", cursor, i+1, opt))
		}
	}

	b.WriteString("+" + border + "+\n")
	return b.String()
}
