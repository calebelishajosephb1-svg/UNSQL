package app

import (
	tea "charm.land/bubbletea/v2"
)

// View renders the complete terminal UI screen for the Bubble Tea v2 runtime.
// Adheres strictly to HOMESCREEN.md (Stage 1) and EXECUTION.md (Stage 2).
func (m Model) View() tea.View {
	width := m.Width
	if width <= 0 {
		width = 80
	}
	height := m.Height
	if height <= 0 {
		height = 24
	}

	var content string
	// Stage 1: Launchpad Screen (clean initial state before query cards, plans, or in-flight turns)
	if m.Stage == StageHome && len(m.Cards) == 0 && len(m.ActivePlan) == 0 && m.Grid.TotalCols() == 0 && !m.InFlightTurn && m.PendingApproval == nil && m.ActiveClarification == nil {
		content = m.RenderHomeScreen(width, height)
	} else {
		// Stage 2: Post-Query Workstation Screen
		content = m.RenderWorkstation(width, height)
	}

	v := tea.NewView(content)
	v.AltScreen = true // Alternate screen buffer invariant (D-168, HOMESCREEN.md §1.1, EXECUTION.md §1.1)
	v.WindowTitle = "UNSQL — Autonomous Database Intelligence & SQL Canvas"
	return v
}
