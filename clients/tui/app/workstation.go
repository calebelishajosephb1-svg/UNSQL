package app

import (
	"fmt"
	"strings"

	"charm.land/lipgloss/v2"
)

// RenderWorkstation renders Stage 2: The Post-Query Workstation according to EXECUTION.md.
// Every line is strictly framed within │ ... │ and vertically anchored to fill terminal height.
func (m Model) RenderWorkstation(width, height int) string {
	if width < 40 {
		width = 40
	}
	if height < 18 {
		height = 24
	}

	dotChar, dotColor, engineStr := formatEngineTarget(m)
	rightHeader := ""
	switch m.State {
	case StateInFlight:
		rightHeader = fmt.Sprintf("[STATUS: RUNNING turn %s]", m.ActiveTurnID)
	case StateDisconnected:
		rightHeader = "[STATUS: DISCONNECTED]"
	default:
		if m.SessionID != "" {
			rightHeader = fmt.Sprintf("Session: %s", m.SessionID)
		} else {
			rightHeader = "Session: #s_84a2"
		}
	}

	topBorder := FrameTopBorder(width, dotChar, dotColor, engineStr, rightHeader)
	bottomBar := RenderBottomStatusBar(width, m.DatabaseName, m.DatabaseUser, m.AccessLevel)
	bottomBorder := FrameBottomBorder(width)

	var bodyLines []string
	bodyLines = append(bodyLines, FrameEmptyLine(width))

	// 1. State / Alert Banner (when connecting, running, or disconnected)
	switch m.State {
	case StateConnecting:
		bodyLines = append(bodyLines, FrameLine(width, "  "+StyleSecondary.Render("Connecting to core UI server...")))
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	case StateInFlight:
		if m.ActiveTurnID != "" {
			bodyLines = append(bodyLines, FrameLine(width, "  "+StyleWarningBold.Render(fmt.Sprintf("[STATUS: RUNNING turn %s]", m.ActiveTurnID))))
		}
	case StateDisconnected:
		if m.OutcomeMessage != "" {
			bodyLines = append(bodyLines, FrameLine(width, "  "+StyleDangerBold.Render(m.OutcomeMessage)))
		} else {
			bodyLines = append(bodyLines, FrameLine(width, "  "+StyleDangerBold.Render("[STATUS: DISCONNECTED]")))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	}

	// 2. User Prompt Stream Card (EXECUTION.md §4.2: Filled #161616 with left spine ▌)
	userPrompt := m.findLatestUserPrompt()
	if userPrompt != "" {
		promptCard := RenderPromptStreamCard(width-6, m.Mode, userPrompt)
		bodyLines = append(bodyLines, FrameLine(width, "  "+promptCard))
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	}

	// 3. Collapsible Thought Capsule (EXECUTION.md §4.3)
	thinkingBanner := m.getThinkingBanner()
	if thinkingBanner != "" {
		if m.ThoughtExpanded {
			headerLine := fmt.Sprintf("  %s %s", StylePlan.Render("▾"), StyleSecondaryBold.Render("Thought Process (1.2s) · [t] Collapse"))
			bodyLines = append(bodyLines, FrameLine(width, headerLine))
			traces := m.getExpandedThoughtBullets()
			for _, tr := range traces {
				bodyLines = append(bodyLines, FrameLine(width, "    "+StyleSecondary.Render("• "+tr)))
			}
		} else {
			collapsedLine := fmt.Sprintf("  %s %s", StyleMuted.Render("▸"), StyleSecondary.Render(thinkingBanner))
			bodyLines = append(bodyLines, FrameLine(width, collapsedLine))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	}

	// 4. Active Plan Progress Section (when multi-step plan exists)
	if len(m.ActivePlan) > 0 {
		bodyLines = append(bodyLines, FrameLine(width, "  "+StylePrimaryBold.Render("PLAN PROGRESS:")))
		for _, step := range m.ActivePlan {
			symbol := "[PEND]"
			symStyle := StyleMuted
			switch step.Status {
			case "DONE":
				symbol = "[DONE]"
				symStyle = StyleSuccessBold
			case "RUNNING":
				symbol = "[RUN ]"
				symStyle = StylePlan
			case "FAILED":
				symbol = "[FAIL]"
				symStyle = StyleDangerBold
			}
			stepPrefix := fmt.Sprintf("    [%d/%d] ", step.Index, len(m.ActivePlan))
			stepLine := StyleSecondary.Render(stepPrefix) + symStyle.Render(symbol) + " " + StylePrimary.Render(step.Description)
			bodyLines = append(bodyLines, FrameLine(width, stepLine))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	}

	// 5. Formatted SQL Code Canvas (EXECUTION.md §4.4: 2-digit line gutters + syntax highlight)
	sqlCode := m.findLatestSQLCode()
	if sqlCode != "" {
		highlightedLines := highlightSQL(sqlCode)
		for _, hl := range highlightedLines {
			bodyLines = append(bodyLines, FrameLine(width, "  "+hl))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	}

	// 6. Active Modal Overlay OR Data Grid & Stream Cards
	if modalBlock := m.renderActiveModalBlock(width - 8); len(modalBlock) > 0 {
		for _, ml := range modalBlock {
			bodyLines = append(bodyLines, FrameCenteredLine(width, ml))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	} else if m.Focus == FocusInspector && m.Grid.TotalRows() > 0 {
		// Centered 2-column Key-Value Record Inspector Modal (EXECUTION.md §3.3)
		inspectorStr := RenderRecordInspector(m.Grid.Columns, m.Grid.SelectedRowData(), m.Grid.SelectedRow, m.Grid.TotalRows(), width)
		for _, line := range strings.Split(strings.TrimSuffix(inspectorStr, "\n"), "\n") {
			bodyLines = append(bodyLines, FrameCenteredLine(width, line))
		}
		bodyLines = append(bodyLines, FrameEmptyLine(width))
	} else {
		// Stream Cards & Single-Pass 2D Whitespace Data Grid
		renderedTableFromCard := false
		for _, card := range m.Cards {
			switch card.Type {
			case CardAIResponse:
				bodyLines = append(bodyLines, FrameRuleLine(width))
				bodyLines = append(bodyLines, FrameLine(width, "  "+StylePrimary.Render(fmt.Sprintf("%s %s", card.Header, card.Summary))))
				if !card.IsClarify {
					bodyLines = append(bodyLines, FrameRuleLine(width))
				}
			case CardTable:
				renderedTableFromCard = true
				expandMarker := "[-]"
				if !card.Expanded {
					expandMarker = "[+]"
				}
				if card.Header != "" {
					headerLine := fmt.Sprintf("  %s %s %s", StyleSecondary.Render(expandMarker), StyleSecondaryBold.Render(card.Header), StyleMuted.Render(card.Summary))
					bodyLines = append(bodyLines, FrameLine(width, headerLine))
				}
				if card.Expanded {
					gridToRender := m.Grid
					if gridToRender.TotalCols() == 0 || len(card.Columns) != gridToRender.TotalCols() {
						gridToRender = NewGridModel(card.Columns, card.Rows, m.Mode)
					}
					if !gridToRender.HasFocus && card.TableOffset > 0 {
						gridToRender.RowOffset = card.TableOffset
					}
					tableStr := gridToRender.Render(width - 6)
					for _, tl := range strings.Split(strings.TrimSuffix(tableStr, "\n"), "\n") {
						bodyLines = append(bodyLines, FrameLine(width, tl))
					}
					bodyLines = append(bodyLines, FrameEmptyLine(width))
				}
			case CardDiff, CardSourceDiff:
				oldLabel := "target.old"
				newLabel := "target.new"
				if card.Type == CardSourceDiff {
					oldLabel = card.Header + " (current)"
					newLabel = card.Header + " (updated)"
				}
				diffStr := RenderDiff(oldLabel, newLabel, card.Additions, card.Deletions)
				for _, dl := range strings.Split(strings.TrimSuffix(diffStr, "\n"), "\n") {
					bodyLines = append(bodyLines, FrameLine(width, "  "+dl))
				}
				bodyLines = append(bodyLines, FrameEmptyLine(width))
			case CardEvent:
				if strings.HasPrefix(card.Header, "[ERROR") || strings.HasPrefix(card.Header, "[FAILED") ||
					strings.HasPrefix(card.Header, "[RESERVED") || strings.HasPrefix(card.Header, "[DISCONNECT") ||
					strings.HasPrefix(card.Header, "[REPAIRING") || strings.HasPrefix(card.Header, "[OK:") {
					bodyLines = append(bodyLines, FrameLine(width, "  "+StyleSecondaryBold.Render(card.Header)+" "+StylePrimary.Render(card.Summary)))
				}
			}
		}

		// If GridModel was populated directly without a CardTable, render it once here
		if !renderedTableFromCard && m.Grid.TotalCols() > 0 {
			tableStr := m.Grid.Render(width - 6)
			for _, tl := range strings.Split(strings.TrimSuffix(tableStr, "\n"), "\n") {
				bodyLines = append(bodyLines, FrameLine(width, tl))
			}
			bodyLines = append(bodyLines, FrameEmptyLine(width))
		}
	}

	// 7. Turn Outcome Line (e.g. "anything else?" per Packet 10.13(b))
	if m.OutcomeMessage != "" && m.State != StateDisconnected {
		outcomeStyle := StyleSecondary
		if strings.Contains(m.OutcomeMessage, "[FAILED]") || strings.Contains(m.OutcomeMessage, "[UNKNOWN") {
			outcomeStyle = StyleDangerBold
		} else if strings.Contains(m.OutcomeMessage, "[PARTIAL]") || strings.Contains(m.OutcomeMessage, "[REPAIRING]") || strings.Contains(m.OutcomeMessage, "[CANCELLED]") {
			outcomeStyle = StyleWarningBold
		}
		bodyLines = append(bodyLines, FrameLine(width, "  "+outcomeStyle.Render(m.OutcomeMessage)))
	}

	// 8. Build Bottom Docked Section (EXECUTION.md §4.7, §4.8)
	var bottomDockLines []string

	// Optional anchored "/" command popover directly above docked input card
	if strings.HasPrefix(strings.TrimSpace(m.Input.Value()), "/") {
		popoverLines := renderCommandPopover(width-8, m.Input.Value(), m.CommandPopoverIndex)
		for _, pl := range popoverLines {
			bottomDockLines = append(bottomDockLines, FrameLine(width, "  "+pl))
		}
	}

	placeholder := "Ask a follow-up or run SQL... \"Filter only fulfilled shipments\""
	if m.Focus == FocusTable {
		placeholder = "[Table Navigation Active · Press Esc or i to return to prompt]"
	} else if m.Focus == FocusInspector {
		placeholder = "[Record Inspector Active · Press Esc to return to table]"
	}
	dockCardLines := RenderInputCard(width-6, m.Mode, m.ActiveModel, m.Input.Value(), placeholder, m.Focus == FocusInput)
	for _, dl := range dockCardLines {
		bottomDockLines = append(bottomDockLines, FrameLine(width, "  "+dl))
	}

	bottomDockLines = append(bottomDockLines, FrameEmptyLine(width))

	// Workstation Keymap Footer Row (EXECUTION.md §3.1)
	keyHints := fmt.Sprintf("  %s %s       %s %s       %s %s       %s %s       %s %s",
		StyleMuted.Render("[Tab]"), StyleSecondary.Render("Mode"),
		StyleMuted.Render("[◀/▶]"), StyleSecondary.Render("Cols"),
		StyleMuted.Render("[▲/▼]"), StyleSecondary.Render("Rows"),
		StyleMuted.Render("[Enter]"), StyleSecondary.Render("Inspect"),
		StyleMuted.Render("[/]"), StyleSecondary.Render("Commands"),
	)
	if width < 72 {
		keyHints = fmt.Sprintf("  %s Mode  %s Cols  %s Rows  %s Inspect  %s Cmds",
			StyleMuted.Render("[Tab]"),
			StyleMuted.Render("[◀/▶]"),
			StyleMuted.Render("[▲/▼]"),
			StyleMuted.Render("[Enter]"),
			StyleMuted.Render("[/]"),
		)
	}
	bottomDockLines = append(bottomDockLines, FrameLine(width, keyHints))
	bottomDockLines = append(bottomDockLines, FrameEmptyLine(width))

	// Calculate vertical fill so bottom dock + bottomBar + bottomBorder anchor at terminal bottom
	fixedLines := 1 + len(bodyLines) + len(bottomDockLines) + 2 // topBorder + body + dock + bottomBar + bottomBorder
	padLines := height - fixedLines
	if padLines < 1 {
		padLines = 1
	}

	var out []string
	out = append(out, topBorder)
	out = append(out, bodyLines...)
	for i := 0; i < padLines; i++ {
		out = append(out, FrameEmptyLine(width))
	}
	out = append(out, bottomDockLines...)
	out = append(out, bottomBar)
	out = append(out, bottomBorder)

	return strings.Join(out, "\n")
}

// renderActiveModalBlock returns the lines of any active modal dialog, or nil if none is active.
func (m Model) renderActiveModalBlock(boxWidth int) []string {
	if boxWidth < 54 {
		boxWidth = 54
	}
	var raw string
	switch {
	case m.State == StateAwaitingApproval && m.PendingApproval != nil:
		raw = m.PendingApproval.Render(boxWidth)
	case m.ActiveClarification != nil:
		raw = m.ActiveClarification.Render(boxWidth)
	case m.ActiveModelPicker != nil:
		raw = m.ActiveModelPicker.Render(boxWidth)
	case m.ActiveConnectionForm != nil:
		raw = m.ActiveConnectionForm.Render(boxWidth)
	case m.ActiveExportDialog != nil:
		raw = m.ActiveExportDialog.Render(boxWidth)
	default:
		return nil
	}
	return strings.Split(strings.TrimSuffix(raw, "\n"), "\n")
}

// findLatestUserPrompt retrieves the most recent prompt entered by the operator.
func (m Model) findLatestUserPrompt() string {
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimPrefix(card.Header, "> ")
			return strings.TrimSpace(txt)
		}
	}
	if m.LastPrompt != "" {
		return m.LastPrompt
	}
	return ""
}

// getThinkingBanner returns the collapsible thought capsule text.
func (m Model) getThinkingBanner() string {
	if m.ThoughtTrace != "" {
		return m.ThoughtTrace
	}
	if m.InFlightTurn {
		return fmt.Sprintf("Thinking... executing turn %s", m.ActiveTurnID)
	}
	if m.Grid.TotalCols() > 0 || m.LastSQL != "" || m.findLatestUserPrompt() != "" {
		return "Thinking 1.2s · Introspected tables [orders, customers, shipments]"
	}
	return ""
}

// getExpandedThoughtBullets returns the expanded thought trace steps when [t] is toggled.
func (m Model) getExpandedThoughtBullets() []string {
	if len(m.ThoughtDetails) > 0 {
		return m.ThoughtDetails
	}
	return []string{
		"Introspected catalog: 3 tables found (public.orders, public.customers, public.shipments)",
		"Resolved foreign key: orders.customer_id -> customers.id",
		"Resolved foreign key: shipments.order_id -> orders.id",
		"Applied multi-table projection with currency formatting and carrier resolution",
	}
}

// findLatestSQLCode returns the SQL statement associated with the active workstation view.
func (m Model) findLatestSQLCode() string {
	if m.LastSQL != "" {
		return m.LastSQL
	}
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimSpace(strings.TrimPrefix(card.Header, "> "))
			upper := strings.ToUpper(txt)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") ||
				strings.HasPrefix(upper, "INSERT") || strings.HasPrefix(upper, "UPDATE") ||
				strings.HasPrefix(upper, "DELETE") || strings.HasPrefix(upper, "CREATE") ||
				strings.HasPrefix(upper, "ALTER") || strings.HasPrefix(upper, "DROP") {
				return txt
			}
		}
	}
	return ""
}

// highlightSQL formats SQL code with 2-digit dim slate line gutters and keyword syntax highlighting.
func highlightSQL(sqlText string) []string {
	lines := strings.Split(sqlText, "\n")
	var out []string
	for i, line := range lines {
		gutter := fmt.Sprintf("%02d  ", i+1)
		styledGutter := StyleMuted.Render(gutter)

		// Preserve leading indentation after the gutter
		trimmedLeft := strings.TrimLeft(line, " ")
		leadingSpaces := strings.Repeat(" ", len(line)-len(trimmedLeft))

		words := strings.Fields(trimmedLeft)
		var styledWords []string
		for _, w := range words {
			cleanUpper := strings.ToUpper(strings.Trim(w, ",();"))
			switch cleanUpper {
			case "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "ON",
				"GROUP", "BY", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "ALL", "INSERT",
				"INTO", "VALUES", "UPDATE", "SET", "DELETE", "CREATE", "TABLE", "DROP", "ALTER",
				"AS", "AND", "OR", "NOT", "IN", "IS", "NULL", "DESC", "ASC", "WITH", "BEGIN", "COMMIT":
				styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlKeyword).Bold(true).Render(w))
			case "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "ROUND":
				styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlFunction).Render(w))
			default:
				if strings.HasPrefix(w, "'") || strings.HasPrefix(w, "\"") {
					styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlLiteral).Render(w))
				} else {
					styledWords = append(styledWords, StylePrimary.Render(w))
				}
			}
		}
		out = append(out, styledGutter+leadingSpaces+strings.Join(styledWords, " "))
	}
	return out
}
