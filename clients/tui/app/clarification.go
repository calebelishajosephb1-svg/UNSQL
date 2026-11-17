package app

import (
	"fmt"
	"strings"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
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
		case "up", "k":
			if len(c.Options) > 0 && c.Selected > 0 {
				c.Selected--
			}
			return "", false, nil
		case "down", "j":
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

// Render renders the clarification prompt and arrow-key selection list using Lip Gloss v2 square modal framing.
func (c *ClarificationState) Render(width int) string {
	boxWidth := width
	if boxWidth < 56 {
		boxWidth = 56
	}
	if boxWidth > 86 {
		boxWidth = 86
	}
	innerW := boxWidth - 2

	headerLeft := "┌─ [CLARIFICATION REQUIRED] "
	headerRight := " [Esc] Cancel ─┐"
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midFill < 1 {
		midFill = 1
	}

	boxLine := func(content string) string {
		cw := lipgloss.Width(content)
		pad := innerW - cw
		if pad < 0 {
			pad = 0
		}
		return StyleMuted.Render("│") + content + strings.Repeat(" ", pad) + StyleMuted.Render("│")
	}

	var lines []string
	lines = append(lines, StyleWarningBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))
	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StylePrimaryBold.Render(c.QuestionText)))
	lines = append(lines, boxLine(""))

	if len(c.Options) > 0 {
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Select resolution using Up/Down arrows and Enter:")))
		for i, opt := range c.Options {
			if i == c.Selected {
				optStr := fmt.Sprintf(" >> [%d] %-42s ", i+1, opt)
				lines = append(lines, boxLine(" "+StylePeachPill.Render(optStr)))
			} else {
				optStr := fmt.Sprintf("    [%d] %s", i+1, opt)
				lines = append(lines, boxLine(StylePrimary.Render(optStr)))
			}
		}
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))
	return strings.Join(lines, "\n")
}
