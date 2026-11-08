package app

import (
	"fmt"
	"strings"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
)

var (
	// Plain, restrained styles per Packet 10.13 & AGENT-PROMPT:
	// No neon, no rounded bubbles, no decorative colours. State is carried by words and symbols.
	textStyle = lipgloss.NewStyle().
			Foreground(lipgloss.Color("255"))

	headerStyle = lipgloss.NewStyle().
			Foreground(lipgloss.Color("255")).
			Bold(true)

	alertStyle = lipgloss.NewStyle().
			Foreground(lipgloss.Color("255")).
			Bold(true)
)

// View renders the terminal UI screen for the Bubble Tea runtime.
func (m Model) View() tea.View {
	width := m.Width
	if width <= 0 {
		width = 80
	}

	separator := strings.Repeat("-", width)

	var b strings.Builder

	// Top status header
	statusText := fmt.Sprintf("[UNSQL] DB: %s | Mode: %s | Access: %s | Model: %s",
		m.DatabaseName, m.Mode, m.AccessLevel, m.ActiveModel)
	b.WriteString(headerStyle.Render(statusText))
	b.WriteString("\n")
	b.WriteString(separator)
	b.WriteString("\n")

	// State-specific banner / announcement
	switch m.State {
	case StateConnecting:
		b.WriteString(textStyle.Render("Connecting to core UI server...\n"))
	case StateAwaitingApproval:
		b.WriteString(alertStyle.Render("[STATUS: APPROVAL REQUIRED]\n"))
	case StateInFlight:
		b.WriteString(alertStyle.Render(fmt.Sprintf("[STATUS: RUNNING turn %s]\n", m.ActiveTurnID)))
	case StateDisconnected:
		b.WriteString(alertStyle.Render("[STATUS: DISCONNECTED]\n"))
	case StateConnected:
		if len(m.Events) == 0 {
			b.WriteString(textStyle.Render("Session ready. Type a SQL query, prompt, or command.\n"))
		}
	}

	// Outcome or notification line
	if m.OutcomeMessage != "" {
		b.WriteString(alertStyle.Render(m.OutcomeMessage))
		b.WriteString("\n")
	}

	// Transcript / Events section
	if len(m.Events) > 0 {
		b.WriteString("\n")
		// Render the most recent events that fit
		startIdx := 0
		if len(m.Events) > 12 {
			startIdx = len(m.Events) - 12
		}
		for _, ev := range m.Events[startIdx:] {
			b.WriteString(textStyle.Render(ev))
			b.WriteString("\n")
		}
	}

	// Footer / prompt area
	b.WriteString("\n")
	b.WriteString(separator)
	b.WriteString("\n")
	if m.InFlightTurn {
		b.WriteString(textStyle.Render("> [executing...] (ctrl+c: request cancellation)\n"))
	} else if m.State == StateDisconnected {
		b.WriteString(textStyle.Render("> (session closed — press q or ctrl+c to exit)\n"))
	} else {
		b.WriteString(textStyle.Render("> (ready — ctrl+c/q: exit)\n"))
	}

	v := tea.NewView(b.String())
	v.AltScreen = false
	return v
}
