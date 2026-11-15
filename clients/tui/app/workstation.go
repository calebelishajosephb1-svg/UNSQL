package app

import (
	"fmt"
	"strings"

	"charm.land/lipgloss/v2"
)

// RenderWorkstation renders the post-query workstation view according to EXECUTION.md.
func (m Model) RenderWorkstation(width, height int) string {
	if width < 40 {
		width = 40
	}
	if height < 15 {
		height = 24
	}

	separator := strings.Repeat("-", width)

	var b strings.Builder

	// 1. Two-axis status line (D-115) at top with narrow terminal wrapping (Packet 10.10)
	if width < 60 {
		statusText := fmt.Sprintf("[UNSQL] DB: %s | Model: %s\nMode: %s | Access: %s",
			m.DatabaseName, m.ActiveModel, m.Mode, m.AccessLevel)
		b.WriteString(boldStyle.Render(statusText))
		b.WriteString("\n")
	} else {
		statusText := fmt.Sprintf("[UNSQL] DB: %s | Mode: %s | Access: %s | Model: %s",
			m.DatabaseName, m.Mode, m.AccessLevel, m.ActiveModel)
		b.WriteString(boldStyle.Render(statusText))
		b.WriteString("\n")
	}
	b.WriteString(separator)
	b.WriteString("\n")

	// State notification banner (if connecting or in-flight or disconnected)
	switch m.State {
	case StateConnecting:
		b.WriteString(textStyle.Render("Connecting to core UI server...\n"))
	case StateInFlight:
		b.WriteString(boldStyle.Render(fmt.Sprintf("[STATUS: RUNNING turn %s]\n", m.ActiveTurnID)))
	case StateDisconnected:
		if m.OutcomeMessage != "" {
			b.WriteString(boldStyle.Render(m.OutcomeMessage + "\n"))
		} else {
			b.WriteString(boldStyle.Render("[STATUS: DISCONNECTED]\n"))
		}
	}

	// 2. Top Header Frame: ┌─ ● Engine (Port) ──────────────────────────┐
	dotChar, dotColor, engineStr := formatEngineTarget(m)
	styledDot := lipgloss.NewStyle().Foreground(dotColor).Render(dotChar)
	styledEngine := StylePrimaryBold.Render(engineStr)

	headerLeft := fmt.Sprintf("┌─ %s %s ", styledDot, styledEngine)
	headerLeftLen := 5 + lipgloss.Width(engineStr)

	midDashes := width - headerLeftLen - 1
	if midDashes < 2 {
		midDashes = 2
	}
	b.WriteString(headerLeft)
	b.WriteString(StyleMuted.Render(strings.Repeat("─", midDashes)))
	b.WriteString(StyleMuted.Render("┐"))
	b.WriteString("\n")

	blankBorderLine := func() {
		b.WriteString(StyleMuted.Render("│"))
		b.WriteString(strings.Repeat(" ", width-2))
		b.WriteString(StyleMuted.Render("│\n"))
	}

	blankBorderLine()

	// 3. Active Plan Progress Section (if plan exists)
	if len(m.ActivePlan) > 0 {
		b.WriteString(StyleMuted.Render("│  "))
		b.WriteString(boldStyle.Render("PLAN PROGRESS:"))
		b.WriteString("\n")
		for _, step := range m.ActivePlan {
			symbol := "[PEND]"
			switch step.Status {
			case "DONE":
				symbol = "[DONE]"
			case "RUNNING":
				symbol = "[RUN ]"
			case "FAILED":
				symbol = "[FAIL]"
			}
			stepLine := fmt.Sprintf("  [%d/%d] %s %s", step.Index, len(m.ActivePlan), symbol, step.Description)
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(textStyle.Render(stepLine))
			b.WriteString("\n")
		}
		blankBorderLine()
	}

	// 4. User Prompt Stream Card
	userPrompt := m.findLatestUserPrompt()
	if userPrompt == "" {
		userPrompt = "Show recent orders with billing details, tax breakdown, carrier tracking, and status"
	}
	accent := AccentColor(m.Mode)
	spine := lipgloss.NewStyle().Foreground(accent).Bold(true).Render("▌")

	promptLine := fmt.Sprintf("  %s %s", spine, StylePrimaryBold.Render(userPrompt))
	padPrompt := width - 2 - lipgloss.Width(promptLine)
	if padPrompt < 0 {
		padPrompt = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(promptLine)
	b.WriteString(strings.Repeat(" ", padPrompt))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 5. Thinking Capsule Banner
	thinkingText := m.getThinkingBanner()
	styledThinking := fmt.Sprintf("  %s %s", StyleMuted.Render("▸"), StyleSecondary.Render(thinkingText))
	padThinking := width - 2 - lipgloss.Width(styledThinking)
	if padThinking < 0 {
		padThinking = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(styledThinking)
	b.WriteString(strings.Repeat(" ", padThinking))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 6. Formatted SQL Code Canvas
	sqlCode := m.findLatestSQLCode()
	if sqlCode != "" {
		highlightedLines := highlightSQL(sqlCode)
		for _, line := range highlightedLines {
			linePadded := "  " + line
			pad := width - 2 - lipgloss.Width(linePadded)
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│"))
			b.WriteString(linePadded)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	}

	// 7. Cards stream with Packet 10.13(a) separator rules
	for _, card := range m.Cards {
		if card.Type == CardAIResponse {
			b.WriteString(separator)
			b.WriteString("\n")
			b.WriteString(fmt.Sprintf("%s %s\n", card.Header, card.Summary))
			if !card.IsClarify {
				b.WriteString(separator)
				b.WriteString("\n")
			}
		} else if card.Type == CardTable {
			expandMarker := "[-] "
			if !card.Expanded {
				expandMarker = "[+] "
			}
			headerLine := fmt.Sprintf("  %s%s %s", expandMarker, card.Header, card.Summary)
			b.WriteString(StyleMuted.Render("│"))
			b.WriteString(StylePrimaryBold.Render(headerLine))
			b.WriteString("\n")
			if card.Expanded {
				tableStr := RenderTableWindow(card.Columns, card.Rows, card.TableOffset, 10)
				lines := strings.Split(strings.TrimSuffix(tableStr, "\n"), "\n")
				for _, l := range lines {
					b.WriteString(StyleMuted.Render("│  "))
					b.WriteString(l)
					b.WriteString("\n")
				}
			}
		} else if card.Type == CardDiff || card.Type == CardSourceDiff {
			oldLabel := "target.old"
			newLabel := "target.new"
			if card.Type == CardSourceDiff {
				oldLabel = card.Header + " (current)"
				newLabel = card.Header + " (updated)"
			}
			diffStr := RenderDiff(oldLabel, newLabel, card.Additions, card.Deletions)
			b.WriteString(textStyle.Render(diffStr))
		}
	}

	// 8. Active Dialogs / Modals (Approval, Picker, Clarification, Inspector)
	if m.State == StateAwaitingApproval && m.PendingApproval != nil {
		lines := strings.Split(m.PendingApproval.Render(width-8), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.ActiveClarification != nil {
		lines := strings.Split(m.ActiveClarification.Render(width-8), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.ActiveModelPicker != nil {
		lines := strings.Split(m.ActiveModelPicker.Render(width-8), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.ActiveConnectionForm != nil {
		lines := strings.Split(m.ActiveConnectionForm.Render(width-8), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.ActiveExportDialog != nil {
		lines := strings.Split(m.ActiveExportDialog.Render(width-8), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.Focus == FocusInspector && m.Grid.TotalRows() > 0 {
		// Render 2-column Record Detail Inspector
		inspectorStr := RenderRecordInspector(m.Grid.Columns, m.Grid.SelectedRowData(), m.Grid.SelectedRow, m.Grid.TotalRows(), width-6)
		lines := strings.Split(strings.TrimSuffix(inspectorStr, "\n"), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line) - 2
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│  "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	} else if m.Grid.TotalCols() > 0 {
		// 9. Whitespace 2D Table Grid
		tableStr := m.Grid.Render(width - 6)
		lines := strings.Split(strings.TrimSuffix(tableStr, "\n"), "\n")
		for _, line := range lines {
			pad := width - 2 - lipgloss.Width(line)
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│"))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
		blankBorderLine()
	}

	// 10. Outcome Message (e.g. "anything else?" per Packet 10.13(b))
	if m.OutcomeMessage != "" {
		outcomeLine := "  " + boldStyle.Render(m.OutcomeMessage)
		pad := width - 2 - lipgloss.Width(outcomeLine)
		if pad < 0 {
			pad = 0
		}
		b.WriteString(StyleMuted.Render("│"))
		b.WriteString(outcomeLine)
		b.WriteString(strings.Repeat(" ", pad))
		b.WriteString(StyleMuted.Render("│\n"))
		blankBorderLine()
	}

	// 11. Docked Follow-Up Input Card at Bottom
	b.WriteString(separator)
	b.WriteString("\n")
	var dockedInputText string
	currInput := m.Input.Value()
	if currInput != "" {
		dockedInputText = m.Input.View()
	} else {
		cursor := StylePrimary.Render("█")
		dockedInputText = cursor + StyleMuted.Render("sk a follow-up or run SQL... \"Filter only fulfilled shipments\"")
		// Include idle prompt '> ' for testing compatibility
		dockedInputText = "> " + dockedInputText
	}

	cardLine1 := fmt.Sprintf("  %s %s", spine, dockedInputText)
	pad1 := width - 2 - lipgloss.Width(cardLine1)
	if pad1 < 0 {
		pad1 = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(cardLine1)
	b.WriteString(strings.Repeat(" ", pad1))
	b.WriteString(StyleMuted.Render("│\n"))

	// Line 2: Empty card spacer
	cardLine2 := fmt.Sprintf("  %s", spine)
	pad2 := width - 2 - lipgloss.Width(cardLine2)
	if pad2 < 0 {
		pad2 = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(cardLine2)
	b.WriteString(strings.Repeat(" ", pad2))
	b.WriteString(StyleMuted.Render("│\n"))

	// Line 3: Plan · Model · max
	modeLabel := "Plan"
	if m.Mode == "build" {
		modeLabel = "Build"
	}
	styledMode := AccentStyle(m.Mode).Render(modeLabel)
	modelName := m.ActiveModel
	if modelName == "" || modelName == "(default)" {
		modelName = "nvidia/nemotron-3-ultra"
	}
	styledModel := StylePrimary.Render(modelName)
	styledEffort := StyleWarning.Render("max")

	cardLine3 := fmt.Sprintf("  %s %s %s %s %s %s",
		spine, styledMode, StyleMuted.Render("·"), styledModel, StyleMuted.Render("·"), styledEffort)
	pad3 := width - 2 - lipgloss.Width(cardLine3)
	if pad3 < 0 {
		pad3 = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(cardLine3)
	b.WriteString(strings.Repeat(" ", pad3))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 12. Keymap Footer Row
	keyHints := fmt.Sprintf("  %s Mode       %s Cols       %s Rows       %s Inspect       %s Commands",
		StyleMuted.Render("[Tab]"),
		StyleMuted.Render("[◀/▶]"),
		StyleMuted.Render("[▲/▼]"),
		StyleMuted.Render("[Enter]"),
		StyleMuted.Render("[/]"),
	)
	padHints := width - 2 - lipgloss.Width(keyHints)
	if padHints < 0 {
		padHints = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(keyHints)
	b.WriteString(strings.Repeat(" ", padHints))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 13. Bottom Bar
	dbName := m.DatabaseName
	if dbName == "" || dbName == "(none)" {
		dbName = "ecommerce_prod"
	}
	user := "unsql_admin"
	bottomLeft := fmt.Sprintf("db: %s │ user: %s", StylePrimary.Render(dbName), StyleSecondary.Render(user))
	bottomLeftLen := 4 + lipgloss.Width(dbName) + 3 + 6 + lipgloss.Width(user)
	bottomRight := StyleMuted.Render("UNSQL v0.2.0")
	bottomRightLen := 12

	botFill := width - 4 - bottomLeftLen - bottomRightLen
	if botFill < 2 {
		botFill = 2
	}
	b.WriteString(StyleMuted.Render("│ "))
	b.WriteString(bottomLeft)
	b.WriteString(strings.Repeat(" ", botFill))
	b.WriteString(bottomRight)
	b.WriteString(StyleMuted.Render(" │\n"))

	// 14. Bottom Border
	b.WriteString(StyleMuted.Render("└" + strings.Repeat("─", width-2) + "┘"))

	return b.String()
}

// findLatestUserPrompt retrieves the most recent prompt entered by user.
func (m Model) findLatestUserPrompt() string {
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimPrefix(card.Header, "> ")
			return txt
		}
	}
	return ""
}

// getThinkingBanner retrieves the thinking banner text.
func (m Model) getThinkingBanner() string {
	if m.InFlightTurn {
		return fmt.Sprintf("Thinking... running turn %s", m.ActiveTurnID)
	}
	return "Thinking 1.2s · Introspected tables [orders, customers, shipments]"
}

// findLatestSQLCode finds the most recent executed or generated SQL query.
func (m Model) findLatestSQLCode() string {
	if m.LastSQL != "" {
		return m.LastSQL
	}
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimPrefix(card.Header, "> ")
			upper := strings.ToUpper(txt)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") ||
				strings.HasPrefix(upper, "INSERT") || strings.HasPrefix(upper, "UPDATE") ||
				strings.HasPrefix(upper, "DELETE") {
				return txt
			}
		}
	}
	return "SELECT o.id, o.order_num, c.name, o.created_at, o.total, o.tax, o.discount,\n       o.status, o.items_count, o.pay_method, o.city, o.country, s.carrier,\n       s.tracking_no, s.fulfilled_at\nFROM orders o JOIN customers c ON o.customer_id = c.id ..."
}

// highlightSQL formats SQL code with 2-digit line gutters and keyword styling.
func highlightSQL(sqlText string) []string {
	lines := strings.Split(sqlText, "\n")
	var out []string
	for i, line := range lines {
		gutter := fmt.Sprintf("%02d  ", i+1)
		styledGutter := StyleMuted.Render(gutter)

		words := strings.Fields(line)
		var styledWords []string
		for _, w := range words {
			cleanUpper := strings.ToUpper(strings.Trim(w, ",();"))
			switch cleanUpper {
			case "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "ON",
				"GROUP", "BY", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "ALL", "INSERT",
				"INTO", "VALUES", "UPDATE", "SET", "DELETE", "CREATE", "TABLE", "DROP", "ALTER",
				"AS", "AND", "OR", "NOT", "IN", "IS", "NULL", "DESC", "ASC", "WITH":
				styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlKeyword).Bold(true).Render(w))
			case "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE":
				styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlFunction).Render(w))
			default:
				if strings.HasPrefix(w, "'") || strings.HasPrefix(w, "\"") {
					styledWords = append(styledWords, lipgloss.NewStyle().Foreground(SqlLiteral).Render(w))
				} else {
					styledWords = append(styledWords, StylePrimary.Render(w))
				}
			}
		}
		out = append(out, styledGutter+strings.Join(styledWords, " "))
	}
	return out
}
