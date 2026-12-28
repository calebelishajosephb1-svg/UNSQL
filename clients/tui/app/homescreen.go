package app

import (
	"fmt"
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
)

// SlashCommandItem defines an entry in the anchored "/" command autocomplete popover.
type SlashCommandItem struct {
	Command     string
	Description string
	Keywords    string
}

func formatEngineTarget(m Model) (string, color.Color, string) {
	if m.State == StateConnecting {
		return "○", FgMuted, "Connecting to core UI server..."
	}
	if m.State == StateDisconnected {
		return "○", ColorDanger, "Core disconnected"
	}
	if m.HandshakeDone && m.DatabaseName == "(none)" {
		return "○", ColorWarning, "Database disconnected · /connect to attach"
	}

	name := map[string]string{
		"oracle": "Oracle", "sqlite": "SQLite", "postgres": "PostgreSQL",
		"mysql": "MySQL", "mariadb": "MariaDB", "duckdb": "DuckDB",
		"mssql": "SQL Server", "db2": "IBM Db2", "clickhouse": "ClickHouse",
		"snowflake": "Snowflake", "access": "Microsoft Access",
	}[strings.ToLower(m.EngineName)]
	if name == "" {
		name = strings.TrimSpace(m.EngineName)
	}
	if name == "" {
		name = "Connected"
	}
	if m.EngineVersion != "" {
		name += " " + m.EngineVersion
	}
	return "●", ColorSuccess, name + "  /  " + m.DatabaseName
}

// renderCommandPopover returns the rows immediately above the composer.
func renderCommandPopover(boxWidth, rows int, inputVal string, selectedIdx int) []string {
	if boxWidth < 18 {
		return nil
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

	count := min(len(matched), max(1, rows))
	start := min(max(0, selectedIdx-count+1), len(matched)-count)
	title := fmt.Sprintf(" Commands %d/%d", selectedIdx+1, len(matched))
	help := "Up/Down Browse   Enter Open   Tab Complete   Esc Close "
	heading := StyleMuted.Render(title)
	if boxWidth >= lipgloss.Width(title)+lipgloss.Width(help)+1 {
		heading += strings.Repeat(" ", boxWidth-lipgloss.Width(title)-lipgloss.Width(help)) + StyleMuted.Render(help)
	}
	lines := []string{fillSurface(heading, boxWidth, BgOverlay)}
	for i := start; i < start+count; i++ {
		item := matched[i]
		marker, bg := "  ", BgOverlay
		if i == selectedIdx {
			marker, bg = "> ", BgContainer
		}
		row := StylePrimaryBold.Render(marker + item.Command)
		if boxWidth >= 42 {
			row += strings.Repeat(" ", max(1, 16-lipgloss.Width(row))) + StyleSecondary.Render(item.hint())
		}
		lines = append(lines, fillSurface(ansi.Truncate(row, boxWidth, "…"), boxWidth, bg))
	}
	return lines
}
