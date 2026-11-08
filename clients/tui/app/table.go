package app

import (
	"fmt"
	"strings"

	"charm.land/lipgloss/v2"
)

// RenderTable renders tabular SQL results as an authentic engine-style ASCII table
// without wrapping or redaction that modifies values (Packet 10.13(c)).
// Large result sets are windowed to maxRows to ensure the terminal remains responsive.
func RenderTable(columns []string, rows [][]string, maxRows int) string {
	if len(columns) == 0 {
		return "(empty result set)\n"
	}

	colCount := len(columns)
	colWidths := make([]int, colCount)

	// Measure column header widths
	for i, col := range columns {
		w := lipgloss.Width(col)
		if w > colWidths[i] {
			colWidths[i] = w
		}
	}

	// Limit inspection and rendering to window
	displayRows := len(rows)
	if maxRows > 0 && displayRows > maxRows {
		displayRows = maxRows
	}

	for r := 0; r < displayRows; r++ {
		row := rows[r]
		for c := 0; c < colCount; c++ {
			val := ""
			if c < len(row) {
				val = row[c]
			}
			w := lipgloss.Width(val)
			if w > colWidths[c] {
				colWidths[c] = w
			}
		}
	}

	// Minimum column width of 1 cell
	for i := range colWidths {
		if colWidths[i] < 1 {
			colWidths[i] = 1
		}
	}

	var b strings.Builder

	// Helper to draw horizontal boundary
	drawBorder := func() {
		b.WriteString("+")
		for _, w := range colWidths {
			b.WriteString(strings.Repeat("-", w+2))
			b.WriteString("+")
		}
		b.WriteString("\n")
	}

	// Top border
	drawBorder()

	// Header row
	b.WriteString("|")
	for i, col := range columns {
		pad := colWidths[i] - lipgloss.Width(col)
		b.WriteString(" ")
		b.WriteString(col)
		b.WriteString(strings.Repeat(" ", pad))
		b.WriteString(" |")
	}
	b.WriteString("\n")

	// Header separator
	drawBorder()

	// Body rows
	for r := 0; r < displayRows; r++ {
		row := rows[r]
		b.WriteString("|")
		for c := 0; c < colCount; c++ {
			val := ""
			if c < len(row) {
				val = row[c]
			}
			pad := colWidths[c] - lipgloss.Width(val)
			b.WriteString(" ")
			b.WriteString(val)
			b.WriteString(strings.Repeat(" ", pad))
			b.WriteString(" |")
		}
		b.WriteString("\n")
	}

	// Bottom border
	drawBorder()

	if len(rows) > displayRows {
		b.WriteString(fmt.Sprintf("... (showing %d of %d rows)\n", displayRows, len(rows)))
	}

	return b.String()
}

// RenderDiff formats schema and data differences in standard unified diff format.
func RenderDiff(oldLabel, newLabel string, additions, deletions []string) string {
	var b strings.Builder
	b.WriteString(fmt.Sprintf("--- %s\n", oldLabel))
	b.WriteString(fmt.Sprintf("+++ %s\n", newLabel))
	for _, del := range deletions {
		b.WriteString(fmt.Sprintf("- %s\n", del))
	}
	for _, add := range additions {
		b.WriteString(fmt.Sprintf("+ %s\n", add))
	}
	return b.String()
}
