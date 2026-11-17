package app

import (
	"fmt"
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"
)

// SlashCommandItem defines an entry in the anchored "/" command autocomplete popover.
type SlashCommandItem struct {
	Command     string
	Description string
}

// DefaultSlashCommands lists the primary UNSQL slash commands for the anchored popover (HOMESCREEN.md §5.2).
var DefaultSlashCommands = []SlashCommandItem{
	{Command: "/connect", Description: "Switch database engine or connection target"},
	{Command: "/model", Description: "Select reasoning model and view probe latency rankings"},
	{Command: "/schema", Description: "Introspect tables, foreign keys, and relationships"},
	{Command: "/tables", Description: "List all tables, views, and row counts in active schema"},
	{Command: "/describe", Description: "Inspect column types, nullable flags, and primary keys"},
	{Command: "/undo", Description: "Rollback previous transactional mutation"},
	{Command: "/explain", Description: "Inspect query cost tree without mutating"},
	{Command: "/export", Description: "Export SELECT query results safely to CSV"},
	{Command: "/mode", Description: "Toggle workflow mode between Plan and Build"},
	{Command: "/help", Description: "Display inline keyboard shortcuts and command reference"},
	{Command: "/exit", Description: "Close session and restore terminal screen"},
}

// FilterSlashCommands returns the subset of slash commands matching the current "/" input prefix.
func FilterSlashCommands(inputVal string) []SlashCommandItem {
	q := strings.ToLower(strings.TrimSpace(inputVal))
	if !strings.HasPrefix(q, "/") {
		return nil
	}
	parts := strings.Fields(q)
	prefix := q
	if len(parts) > 0 {
		prefix = parts[0]
	}
	var matched []SlashCommandItem
	for _, item := range DefaultSlashCommands {
		if prefix == "/" || strings.HasPrefix(strings.ToLower(item.Command), prefix) {
			matched = append(matched, item)
		}
	}
	if len(matched) == 0 {
		return DefaultSlashCommands[:5]
	}
	if len(matched) > 6 {
		return matched[:6]
	}
	return matched
}

// RenderHomeScreen renders Stage 1: The Launchpad Screen according to HOMESCREEN.md.
// Spans the exact terminal width and height with vertically centered branding and input card.
func (m Model) RenderHomeScreen(width, height int) string {
	if width < 40 {
		width = 40
	}
	if height < 16 {
		height = 24
	}

	dotChar, dotColor, engineStr := formatEngineTarget(m)
	rightHeader := ""
	switch m.State {
	case StateConnected:
		if m.SessionID != "" {
			rightHeader = fmt.Sprintf("Session: %s · Session ready.", m.SessionID)
		} else {
			rightHeader = "Session ready."
		}
	case StateInFlight:
		rightHeader = fmt.Sprintf("[STATUS: RUNNING turn %s]", m.ActiveTurnID)
	case StateDisconnected:
		rightHeader = "[STATUS: DISCONNECTED]"
	}

	topBorder := FrameTopBorder(width, dotChar, dotColor, engineStr, rightHeader)
	bottomBar := RenderBottomStatusBar(width, m.DatabaseName, m.DatabaseUser, m.AccessLevel)
	bottomBorder := FrameBottomBorder(width)

	// Build center content lines
	var centerLines []string

	// Optional alert banner if disconnected with an outcome message (e.g. D-168 unknown outcome)
	if m.State == StateDisconnected && m.OutcomeMessage != "" {
		centerLines = append(centerLines, FrameCenteredLine(width, StyleDangerBold.Render(m.OutcomeMessage)))
		centerLines = append(centerLines, FrameEmptyLine(width))
	} else if m.State == StateInFlight && m.ActiveTurnID != "" {
		statusBanner := fmt.Sprintf("[STATUS: RUNNING turn %s]", m.ActiveTurnID)
		centerLines = append(centerLines, FrameCenteredLine(width, StyleWarningBold.Render(statusBanner)))
		centerLines = append(centerLines, FrameEmptyLine(width))
	}

	// If a full modal dialog is open on the Home Screen, render it centered
	if modalBlock := m.renderActiveModalBlock(width - 8); len(modalBlock) > 0 {
		centerLines = append(centerLines, FrameCenteredLine(width, StylePrimaryBold.Render("U N S Q L")))
		centerLines = append(centerLines, FrameEmptyLine(width))
		for _, ml := range modalBlock {
			centerLines = append(centerLines, FrameCenteredLine(width, ml))
		}
	} else {
		// 1. Brand Wordmark & Subtitle (HOMESCREEN.md §3, §4.2)
		wordmark := StylePrimaryBold.Render("UNSQL")
		subtitle := StyleSecondary.Render("Autonomous Database Intelligence & SQL Canvas")
		centerLines = append(centerLines, FrameCenteredLine(width, wordmark))
		centerLines = append(centerLines, FrameCenteredLine(width, subtitle))
		centerLines = append(centerLines, FrameEmptyLine(width))
		centerLines = append(centerLines, FrameEmptyLine(width))

		// Card width calculation (HOMESCREEN.md §3: centered floating container)
		cardWidth := width - 16
		if cardWidth > 76 {
			cardWidth = 76
		}
		if cardWidth < width-4 {
			if cardWidth < 48 {
				cardWidth = width - 6
			}
		}
		if cardWidth < 32 {
			cardWidth = 32
		}

		// 2. Optional Anchored Command Popover directly above the input card when typing "/"
		if strings.HasPrefix(strings.TrimSpace(m.Input.Value()), "/") {
			popoverLines := renderCommandPopover(cardWidth, m.Input.Value(), m.CommandPopoverIndex)
			for _, pl := range popoverLines {
				centerLines = append(centerLines, FrameCenteredLine(width, pl))
			}
		}

		// 3. Central Input Hub (OpenCode Filled #161616 Left-Spine Card)
		placeholder := "Ask anything or run SQL... \"Show top customers\""
		cardLines := RenderInputCard(cardWidth, m.Mode, m.ActiveModel, m.Input.Value(), placeholder, m.Focus == FocusInput)
		for _, cl := range cardLines {
			centerLines = append(centerLines, FrameCenteredLine(width, cl))
		}

		centerLines = append(centerLines, FrameEmptyLine(width))

		// 4. Keymap Footer (Directly Beneath Input, HOMESCREEN.md §4.4)
		shortcuts := fmt.Sprintf("%s %s        %s %s        %s %s        %s %s",
			StyleMuted.Render("[Tab]"), StyleSecondary.Render("Toggle Mode"),
			StyleMuted.Render("[/]"), StyleSecondary.Render("Commands"),
			StyleMuted.Render("[Ctrl+O]"), StyleSecondary.Render("Connect DB"),
			StyleMuted.Render("[?]"), StyleSecondary.Render("Help"),
		)
		if width < 72 {
			shortcuts = fmt.Sprintf("%s Mode   %s Cmds   %s DB   %s Help",
				StyleMuted.Render("[Tab]"),
				StyleMuted.Render("[/]"),
				StyleMuted.Render("[Ctrl+O]"),
				StyleMuted.Render("[?]"),
			)
		}
		centerLines = append(centerLines, FrameCenteredLine(width, shortcuts))

		if m.OutcomeMessage != "" && m.State != StateDisconnected {
			centerLines = append(centerLines, FrameEmptyLine(width))
			centerLines = append(centerLines, FrameCenteredLine(width, StyleSecondary.Render(m.OutcomeMessage)))
		}
	}

	// Calculate vertical distribution to fill exact terminal height:
	// Total lines = 1 (topBorder) + topPad + len(centerLines) + bottomPad + 1 (bottomBar) + 1 (bottomBorder)
	availBodyLines := height - 3
	if availBodyLines < len(centerLines)+2 {
		availBodyLines = len(centerLines) + 2
	}
	totalPad := availBodyLines - len(centerLines)
	topPad := totalPad / 2
	bottomPad := totalPad - topPad

	var out []string
	out = append(out, topBorder)
	for i := 0; i < topPad; i++ {
		out = append(out, FrameEmptyLine(width))
	}
	out = append(out, centerLines...)
	for i := 0; i < bottomPad; i++ {
		out = append(out, FrameEmptyLine(width))
	}
	out = append(out, bottomBar)
	out = append(out, bottomBorder)

	return strings.Join(out, "\n")
}

// formatEngineTarget formats the top-left infrastructure target badge (HOMESCREEN.md §4.1).
func formatEngineTarget(m Model) (string, color.Color, string) {
	if m.State == StateConnecting {
		return "○", FgMuted, "Connecting to core UI server..."
	}
	if m.State == StateDisconnected {
		return "○", ColorDanger, "Disconnected · /connect to attach"
	}

	engine := strings.ToLower(strings.TrimSpace(m.EngineName))
	db := strings.TrimSpace(m.DatabaseName)
	switch {
	case strings.Contains(engine, "postgres"):
		return "●", ColorSuccess, "PostgreSQL 16 (:5432)"
	case strings.Contains(engine, "duckdb"):
		return "●", ColorSuccess, "DuckDB (embedded:local)"
	case strings.Contains(engine, "oracle"):
		return "●", ColorSuccess, "Oracle 23c (:1521)"
	case strings.Contains(engine, "mysql") || strings.Contains(engine, "mariadb"):
		return "●", ColorSuccess, "MySQL 8.0 (:3306)"
	case strings.Contains(engine, "mssql") || strings.Contains(engine, "sqlserver"):
		return "●", ColorSuccess, "SQL Server (:1433)"
	case strings.Contains(engine, "db2"):
		return "●", ColorSuccess, "IBM Db2 (:50000)"
	case strings.Contains(engine, "clickhouse"):
		return "●", ColorSuccess, "ClickHouse (:8123)"
	default:
		if db == "" || db == "(none)" {
			return "●", ColorSuccess, "PostgreSQL 16 (:5432)"
		}
		if strings.HasSuffix(strings.ToLower(db), ".duckdb") {
			return "●", ColorSuccess, fmt.Sprintf("DuckDB (%s)", db)
		}
		return "●", ColorSuccess, fmt.Sprintf("SQLite3 (%s)", db)
	}
}

// renderCommandPopover renders the OpenCode-style anchored command autocomplete popover
// with warm peach/salmon (#FFB088) selection highlight (HOMESCREEN.md §5.2).
func renderCommandPopover(boxWidth int, inputVal string, selectedIdx int) []string {
	if boxWidth < 48 {
		boxWidth = 48
	}
	matched := FilterSlashCommands(inputVal)
	if len(matched) == 0 {
		return nil
	}
	if selectedIdx < 0 {
		selectedIdx = 0
	}
	if selectedIdx >= len(matched) {
		selectedIdx = len(matched) - 1
	}

	headerLeft := "┌─ Commands "
	headerRight := " [↑/↓] Navigate · [Tab] Complete ─┐"
	midDashes := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midDashes < 1 {
		headerRight = " ─┐"
		midDashes = boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
		if midDashes < 1 {
			midDashes = 1
		}
	}

	var lines []string
	lines = append(lines, StyleMuted.Render(headerLeft+strings.Repeat("─", midDashes)+headerRight))

	innerW := boxWidth - 2
	for i, item := range matched {
		cmdCol := fmt.Sprintf("  %-11s ", item.Command)
		descText := item.Description
		maxDesc := innerW - len(cmdCol) - 1
		if maxDesc > 0 && len(descText) > maxDesc {
			descText = descText[:maxDesc]
		}
		rowRawLen := len(cmdCol) + lipgloss.Width(descText)
		pad := innerW - rowRawLen
		if pad < 0 {
			pad = 0
		}

		if i == selectedIdx {
			// OpenCode signature solid warm peach highlight bar (#FFB088) with dark text
			fullRow := cmdCol + descText + strings.Repeat(" ", pad)
			styledRow := StylePeachPill.Render(fullRow)
			lines = append(lines, StyleMuted.Render("│")+styledRow+StyleMuted.Render("│"))
		} else {
			overlayCmd := lipgloss.NewStyle().Foreground(FgPrimary).Background(BgOverlay).Bold(true).Render(cmdCol)
			overlayDesc := lipgloss.NewStyle().Foreground(FgSecondary).Background(BgOverlay).Render(descText + strings.Repeat(" ", pad))
			lines = append(lines, StyleMuted.Render("│")+overlayCmd+overlayDesc+StyleMuted.Render("│"))
		}
	}

	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", boxWidth-2)+"┘"))
	return lines
}
