package app

import (
	"fmt"
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"
)

// RenderHomeScreen renders the Launchpad view according to HOMESCREEN.md.
func (m Model) RenderHomeScreen(width, height int) string {
	if width < 40 {
		width = 40
	}
	if height < 15 {
		height = 24
	}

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

	// 3. State notification banner (if connecting or in-flight or disconnected)
	switch m.State {
	case StateConnecting:
		b.WriteString(StyleMuted.Render("│  "))
		b.WriteString(textStyle.Render("Connecting to core UI server...\n"))
	case StateInFlight:
		b.WriteString(StyleMuted.Render("│  "))
		b.WriteString(boldStyle.Render(fmt.Sprintf("[STATUS: RUNNING turn %s]\n", m.ActiveTurnID)))
	case StateDisconnected:
		b.WriteString(StyleMuted.Render("│  "))
		if m.OutcomeMessage != "" {
			b.WriteString(boldStyle.Render(m.OutcomeMessage + "\n"))
		} else {
			b.WriteString(boldStyle.Render("[STATUS: DISCONNECTED]\n"))
		}
	}

	// 4. Center Branding
	titleText := "UNSQL"
	styledTitle := lipgloss.NewStyle().
		Foreground(FgPrimary).
		Bold(true).
		Render(titleText)
	titlePad := (width - 2 - lipgloss.Width(titleText)) / 2
	if titlePad < 0 {
		titlePad = 0
	}
	titleRightPad := width - 2 - titlePad - lipgloss.Width(titleText)
	if titleRightPad < 0 {
		titleRightPad = 0
	}

	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", titlePad))
	b.WriteString(styledTitle)
	b.WriteString(strings.Repeat(" ", titleRightPad))
	b.WriteString(StyleMuted.Render("│\n"))

	// Subtitle: Autonomous Database Intelligence & SQL Canvas · Session ready.
	subtitleText := "Autonomous Database Intelligence & SQL Canvas · Session ready."
	styledSubtitle := StyleSecondary.Render(subtitleText)
	subPad := (width - 2 - lipgloss.Width(subtitleText)) / 2
	if subPad < 0 {
		subPad = 0
	}
	subRightPad := width - 2 - subPad - lipgloss.Width(subtitleText)
	if subRightPad < 0 {
		subRightPad = 0
	}

	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", subPad))
	b.WriteString(styledSubtitle)
	b.WriteString(strings.Repeat(" ", subRightPad))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// Modals (ModelPicker, ConnectionForm, ExportDialog, CommandPopover)
	if m.ActiveModelPicker != nil {
		modalLines := strings.Split(m.ActiveModelPicker.Render(width-10), "\n")
		for _, line := range modalLines {
			pad := width - 2 - lipgloss.Width(line)
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│ "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad-1))
			b.WriteString(StyleMuted.Render("│\n"))
		}
	} else if m.ActiveConnectionForm != nil {
		modalLines := strings.Split(m.ActiveConnectionForm.Render(width-10), "\n")
		for _, line := range modalLines {
			pad := width - 2 - lipgloss.Width(line)
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│ "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad-1))
			b.WriteString(StyleMuted.Render("│\n"))
		}
	} else if m.ActiveExportDialog != nil {
		modalLines := strings.Split(m.ActiveExportDialog.Render(width-10), "\n")
		for _, line := range modalLines {
			pad := width - 2 - lipgloss.Width(line)
			if pad < 0 {
				pad = 0
			}
			b.WriteString(StyleMuted.Render("│ "))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", pad-1))
			b.WriteString(StyleMuted.Render("│\n"))
		}
	} else if strings.HasPrefix(m.Input.Value(), "/") {
		popoverLines := renderCommandPopover(width - 12)
		for _, line := range popoverLines {
			linePad := (width - 2 - lipgloss.Width(line)) / 2
			if linePad < 0 {
				linePad = 0
			}
			rightPad := width - 2 - linePad - lipgloss.Width(line)
			if rightPad < 0 {
				rightPad = 0
			}
			b.WriteString(StyleMuted.Render("│"))
			b.WriteString(strings.Repeat(" ", linePad))
			b.WriteString(line)
			b.WriteString(strings.Repeat(" ", rightPad))
			b.WriteString(StyleMuted.Render("│\n"))
		}
	}

	// 5. Central Input Card (OpenCode filled left-spine card)
	cardWidth := width - 16
	if cardWidth < 50 {
		cardWidth = 50
	}
	if cardWidth > 80 {
		cardWidth = 80
	}
	cardPadLeft := (width - 2 - cardWidth) / 2
	if cardPadLeft < 1 {
		cardPadLeft = 1
	}
	cardPadRight := width - 2 - cardPadLeft - cardWidth
	if cardPadRight < 0 {
		cardPadRight = 0
	}

	accent := AccentColor(m.Mode)
	spine := lipgloss.NewStyle().Foreground(accent).Bold(true).Render("▌")

	// Line 1: Input text or placeholder with inverted cursor
	var line1Text string
	currInput := m.Input.Value()
	if currInput != "" {
		line1Text = m.Input.View()
	} else {
		cursor := StylePrimary.Render("█")
		line1Text = cursor + StyleMuted.Render("sk anything or run SQL... \"Show top customers\"")
	}

	cardLine1Content := spine + " " + line1Text
	pad1 := cardWidth - 2 - lipgloss.Width(line1Text)
	if pad1 < 0 {
		pad1 = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", cardPadLeft))
	b.WriteString(cardLine1Content)
	b.WriteString(strings.Repeat(" ", pad1))
	b.WriteString(strings.Repeat(" ", cardPadRight))
	b.WriteString(StyleMuted.Render("│\n"))

	// Line 2: Empty card spacer
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", cardPadLeft))
	b.WriteString(spine)
	b.WriteString(strings.Repeat(" ", cardWidth-1))
	b.WriteString(strings.Repeat(" ", cardPadRight))
	b.WriteString(StyleMuted.Render("│\n"))

	// Line 3: Status Line: Mode · Model · Effort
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

	cardLine3Content := fmt.Sprintf("%s %s %s %s %s %s",
		spine, styledMode, StyleMuted.Render("·"), styledModel, StyleMuted.Render("·"), styledEffort)
	cardLine3Len := 2 + lipgloss.Width(modeLabel) + 3 + lipgloss.Width(modelName) + 3 + 3
	pad3 := cardWidth - cardLine3Len
	if pad3 < 0 {
		pad3 = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", cardPadLeft))
	b.WriteString(cardLine3Content)
	b.WriteString(strings.Repeat(" ", pad3))
	b.WriteString(strings.Repeat(" ", cardPadRight))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 6. Centered Keymap Footer
	shortcuts := fmt.Sprintf("%s Toggle Mode        %s Commands        %s Connect DB        %s Help",
		StyleMuted.Render("[Tab]"), StyleMuted.Render("[/]"), StyleMuted.Render("[Ctrl+O]"), StyleMuted.Render("[?]"))
	shortcutsLen := lipgloss.Width("[Tab] Toggle Mode        [/] Commands        [Ctrl+O] Connect DB        [?] Help")
	scPad := (width - 2 - shortcutsLen) / 2
	if scPad < 0 {
		scPad = 0
	}
	scRightPad := width - 2 - scPad - shortcutsLen
	if scRightPad < 0 {
		scRightPad = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", scPad))
	b.WriteString(shortcuts)
	b.WriteString(strings.Repeat(" ", scRightPad))
	b.WriteString(StyleMuted.Render("│\n"))

	blankBorderLine()

	// 7. Bottom Bar: db: <db> │ user: <user> ... UNSQL v0.2.0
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

	// 8. Bottom Border: └────────────────────────────┘
	b.WriteString(StyleMuted.Render("└" + strings.Repeat("─", width-2) + "┘"))

	return b.String()
}

// formatEngineTarget formats the database target string and status indicator.
func formatEngineTarget(m Model) (string, color.Color, string) {
	if m.State == StateConnecting {
		return "○", FgMuted, "Connecting to core UI server..."
	}
	if m.State == StateDisconnected {
		return "○", FgMuted, "Disconnected · /connect to attach"
	}

	engine := strings.ToLower(m.EngineName)
	switch {
	case strings.Contains(engine, "postgres"):
		return "●", ColorSuccess, "PostgreSQL 16 (:5432)"
	case strings.Contains(engine, "duckdb"):
		return "●", ColorSuccess, "DuckDB (embedded:local)"
	case strings.Contains(engine, "oracle"):
		return "●", ColorSuccess, "Oracle 23c (:1521)"
	case strings.Contains(engine, "mysql"):
		return "●", ColorSuccess, "MySQL 8.0 (:3306)"
	default:
		db := m.DatabaseName
		if db == "" || db == "(none)" {
			db = "app.db"
		}
		return "●", ColorSuccess, fmt.Sprintf("SQLite3 (%s)", db)
	}
}

// renderCommandPopover returns lines for the anchored command menu.
func renderCommandPopover(boxWidth int) []string {
	if boxWidth < 50 {
		boxWidth = 50
	}
	header := "┌─ Commands " + strings.Repeat("─", boxWidth-13) + "┐"
	commands := []struct {
		cmd  string
		desc string
	}{
		{"/connect", "Switch database engine or connection target"},
		{"/model", "Select reasoning model and view probe latency rankings"},
		{"/schema", "Introspect tables, foreign keys, and relationships"},
		{"/undo", "Rollback previous transactional mutation"},
		{"/explain", "Inspect query cost tree without mutating"},
	}

	lines := []string{StyleMuted.Render(header)}
	for _, c := range commands {
		pair := fmt.Sprintf("  %-12s %s", StylePrimaryBold.Render(c.cmd), StyleSecondary.Render(c.desc))
		pad := boxWidth - 2 - lipgloss.Width(pair)
		if pad < 0 {
			pad = 0
		}
		lines = append(lines, StyleMuted.Render("│")+pair+strings.Repeat(" ", pad)+StyleMuted.Render("│"))
	}
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", boxWidth-2)+"┘"))
	return lines
}
