package app

import (
	"fmt"
	"strings"

	"charm.land/lipgloss/v2"
)

// GridModel manages the 2D windowed tabular result view (Packet 10.10, EXECUTION.md).
type GridModel struct {
	Columns      []string
	Rows         [][]string
	ColOffset    int // Horizontal column window start (0-based)
	RowOffset    int // Vertical row window start (0-based)
	SelectedRow  int // Currently highlighted row cursor index (0-based)
	VisibleRows  int // Number of rows to show per page (default 7)
	VisibleCols  int // Number of columns visible in current viewport
	HasFocus     bool
	WorkflowMode string // "plan" vs "build"
}

// NewGridModel creates an initialized GridModel.
func NewGridModel(columns []string, rows [][]string, mode string) GridModel {
	return GridModel{
		Columns:      columns,
		Rows:         rows,
		ColOffset:    0,
		RowOffset:    0,
		SelectedRow:  0,
		VisibleRows:  7, // Standard 7 rows per EXECUTION.md
		VisibleCols:  6,
		HasFocus:     false,
		WorkflowMode: mode,
	}
}

// TotalRows returns total number of data rows.
func (g GridModel) TotalRows() int {
	return len(g.Rows)
}

// TotalCols returns total number of columns.
func (g GridModel) TotalCols() int {
	return len(g.Columns)
}

// PanLeft shifts visible column window left by 1.
func (g *GridModel) PanLeft() {
	if g.ColOffset > 0 {
		g.ColOffset--
	}
}

// PanRight shifts visible column window right by 1.
func (g *GridModel) PanRight() {
	if g.ColOffset+1 < len(g.Columns) {
		g.ColOffset++
	}
}

// CursorUp moves the row selection cursor up by 1.
func (g *GridModel) CursorUp() {
	if g.SelectedRow > 0 {
		g.SelectedRow--
		if g.SelectedRow < g.RowOffset {
			g.RowOffset = g.SelectedRow
		}
	}
}

// CursorDown moves the row selection cursor down by 1.
func (g *GridModel) CursorDown() {
	if g.SelectedRow+1 < len(g.Rows) {
		g.SelectedRow++
		if g.SelectedRow >= g.RowOffset+g.VisibleRows {
			g.RowOffset = g.SelectedRow - g.VisibleRows + 1
		}
	}
}

// PageUp scrolls up by a full page.
func (g *GridModel) PageUp() {
	g.RowOffset -= g.VisibleRows
	if g.RowOffset < 0 {
		g.RowOffset = 0
	}
	g.SelectedRow = g.RowOffset
}

// PageDown scrolls down by a full page.
func (g *GridModel) PageDown() {
	maxOffset := len(g.Rows) - g.VisibleRows
	if maxOffset < 0 {
		maxOffset = 0
	}
	g.RowOffset += g.VisibleRows
	if g.RowOffset > maxOffset {
		g.RowOffset = maxOffset
	}
	g.SelectedRow = g.RowOffset
}

// Home jumps to Row 0, Col 0.
func (g *GridModel) Home() {
	g.ColOffset = 0
	g.RowOffset = 0
	g.SelectedRow = 0
}

// End jumps to bottom row.
func (g *GridModel) End() {
	maxOffset := len(g.Rows) - g.VisibleRows
	if maxOffset < 0 {
		maxOffset = 0
	}
	g.RowOffset = maxOffset
	if len(g.Rows) > 0 {
		g.SelectedRow = len(g.Rows) - 1
	}
}

// SelectedRowData returns the values of the currently selected row, or nil.
func (g GridModel) SelectedRowData() []string {
	if g.SelectedRow >= 0 && g.SelectedRow < len(g.Rows) {
		return g.Rows[g.SelectedRow]
	}
	return nil
}

// Render returns the 2D windowed tabular view without vertical fences.
func (g *GridModel) Render(availWidth int) string {
	if len(g.Columns) == 0 {
		return StyleMuted.Render("(empty result set)\n")
	}

	totalCols := len(g.Columns)
	totalRows := len(g.Rows)

	if g.ColOffset < 0 {
		g.ColOffset = 0
	}
	if g.ColOffset >= totalCols && totalCols > 0 {
		g.ColOffset = totalCols - 1
	}

	if g.RowOffset < 0 {
		g.RowOffset = 0
	}
	if g.RowOffset >= totalRows && totalRows > 0 {
		g.RowOffset = totalRows - 1
	}

	visRowsLimit := g.VisibleRows
	if visRowsLimit <= 0 {
		visRowsLimit = 7
	}

	endRow := totalRows
	if g.RowOffset+visRowsLimit < endRow {
		endRow = g.RowOffset + visRowsLimit
	}
	windowRows := g.Rows[g.RowOffset:endRow]

	// Determine which columns fit in availWidth
	// We first calculate column widths for all columns starting at ColOffset
	var fittedCols []int
	currentW := 0
	cursorPrefixLen := 2 // "  " or "▶ "

	for c := g.ColOffset; c < totalCols; c++ {
		colName := g.Columns[c]
		colW := lipgloss.Width(colName)

		// Check window rows for maximum width
		for _, row := range windowRows {
			if c < len(row) {
				cw := lipgloss.Width(row[c])
				if cw > colW {
					colW = cw
				}
			}
		}

		// Minimum column width 1
		if colW < 1 {
			colW = 1
		}

		addedW := colW
		if len(fittedCols) > 0 {
			addedW += 3 // 3ch whitespace gap between columns
		}

		if len(fittedCols) > 0 && currentW+cursorPrefixLen+addedW > availWidth && availWidth > 40 {
			break // Doesn't fit in terminal width
		}

		fittedCols = append(fittedCols, c)
		currentW += addedW
	}

	if len(fittedCols) == 0 && totalCols > 0 {
		fittedCols = append(fittedCols, g.ColOffset)
	}
	g.VisibleCols = len(fittedCols)

	// Build column widths slice for visible columns
	visColWidths := make([]int, len(fittedCols))
	visIsNumeric := make([]bool, len(fittedCols))

	for i, c := range fittedCols {
		colW := lipgloss.Width(g.Columns[c])
		for _, row := range windowRows {
			if c < len(row) {
				cw := lipgloss.Width(row[c])
				if cw > colW {
					colW = cw
				}
			}
		}
		if colW < 1 {
			colW = 1
		}
		visColWidths[i] = colW
		visIsNumeric[i] = isNumericColumn(g.Columns[c], g.Rows, c)
	}

	var b strings.Builder

	// 1. Header row
	b.WriteString("  ") // Prefix indent
	for i, c := range fittedCols {
		if i > 0 {
			b.WriteString("   ") // 3ch whitespace separator
		}
		colName := g.Columns[c]
		w := visColWidths[i]
		pad := w - lipgloss.Width(colName)
		if pad < 0 {
			pad = 0
		}

		var formattedHeader string
		if visIsNumeric[i] {
			// Right-align numeric column header
			formattedHeader = strings.Repeat(" ", pad) + colName
		} else {
			// Left-align text column header
			formattedHeader = colName + strings.Repeat(" ", pad)
		}
		b.WriteString(StyleSecondaryBold.Render(formattedHeader))
	}
	b.WriteString("\n")

	// 2. Hairline divider rule (matching table width)
	tableContentWidth := 0
	for i, w := range visColWidths {
		if i > 0 {
			tableContentWidth += 3
		}
		tableContentWidth += w
	}
	if tableContentWidth < 20 {
		tableContentWidth = 20
	}
	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(strings.Repeat("─", tableContentWidth)))
	b.WriteString("\n")

	// 3. Window body rows
	cursorStyle := AccentStyle(g.WorkflowMode)

	for rIdx, row := range windowRows {
		actualRowIdx := g.RowOffset + rIdx
		isSelected := g.HasFocus && (actualRowIdx == g.SelectedRow)

		if isSelected {
			b.WriteString(cursorStyle.Render("▶ "))
		} else {
			b.WriteString("  ")
		}

		for i, c := range fittedCols {
			if i > 0 {
				b.WriteString("   ") // 3ch whitespace
			}
			val := ""
			if c < len(row) {
				val = row[c]
			}
			w := visColWidths[i]
			pad := w - lipgloss.Width(val)
			if pad < 0 {
				pad = 0
			}

			var cellText string
			if visIsNumeric[i] {
				// Right-aligned numeric/currency
				cellText = strings.Repeat(" ", pad) + val
			} else {
				// Left-aligned text
				cellText = val + strings.Repeat(" ", pad)
			}

			// Format semantic status dots if present
			formattedCell := formatStatusCell(cellText)
			b.WriteString(formattedCell)
		}
		b.WriteString("\n")
	}

	// 4. Hairline divider rule beneath data rows
	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(strings.Repeat("─", tableContentWidth)))
	b.WriteString("\n")

	// 5. 2D Navigation Tracker
	colStart := g.ColOffset + 1
	colEnd := g.ColOffset + len(fittedCols)
	rowStart := g.RowOffset + 1
	rowEnd := endRow
	if totalRows == 0 {
		rowStart = 0
		rowEnd = 0
	}

	navTracker := fmt.Sprintf("Cols %d–%d of %d [◀/▶] · Rows %d–%d of %d [▲/▼]",
		colStart, colEnd, totalCols, rowStart, rowEnd, totalRows)
	if totalRows > len(windowRows) {
		navTracker += fmt.Sprintf(" (showing rows %d-%d of %d; PgUp/PgDn to page)", rowStart, rowEnd, totalRows)
	}

	actionsHint := "[Enter] Inspect · [x] Export"
	spacePad := tableContentWidth - lipgloss.Width(navTracker) - lipgloss.Width(actionsHint)
	if spacePad < 2 {
		spacePad = 2
	}

	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(navTracker))
	b.WriteString(strings.Repeat(" ", spacePad))
	b.WriteString(StyleMuted.Render(actionsHint))
	b.WriteString("\n")

	return b.String()
}

// formatStatusCell adds semantic glyph highlights to status indicators.
func formatStatusCell(text string) string {
	if strings.Contains(text, "●") {
		return strings.Replace(text, "●", StyleSuccess.Render("●"), 1)
	}
	if strings.Contains(text, "▲") {
		return strings.Replace(text, "▲", StyleWarning.Render("▲"), 1)
	}
	if strings.Contains(text, "○") {
		return strings.Replace(text, "○", StyleSecondary.Render("○"), 1)
	}
	return StylePrimary.Render(text)
}

// isNumericColumn detects whether a column contains numeric, integer, or currency values.
func isNumericColumn(colName string, rows [][]string, colIdx int) bool {
	upper := strings.ToUpper(strings.TrimSpace(colName))
	switch upper {
	case "ID", "TOTAL", "TAX", "DISCOUNT", "REVENUE", "PRICE", "AMOUNT",
		"ITEMS", "ITEMS_COUNT", "COUNT", "QTY", "QUANTITY", "SALARY",
		"COST", "BALANCE", "SUM", "AVG", "MIN", "MAX":
		return true
	}

	numericHits := 0
	sampleRows := 0
	for i := 0; i < len(rows) && i < 15; i++ {
		if colIdx < len(rows[i]) {
			val := strings.TrimSpace(rows[i][colIdx])
			if val != "" {
				sampleRows++
				if isNumericValue(val) {
					numericHits++
				}
			}
		}
	}
	return sampleRows > 0 && (float64(numericHits)/float64(sampleRows) >= 0.8)
}

// isNumericValue tests if a string value represents a number or currency amount.
func isNumericValue(val string) bool {
	s := strings.TrimSpace(val)
	if s == "" {
		return false
	}
	s = strings.TrimPrefix(s, "$")
	s = strings.TrimPrefix(s, "€")
	s = strings.TrimPrefix(s, "£")
	s = strings.TrimPrefix(s, "+")
	s = strings.TrimPrefix(s, "-")
	s = strings.TrimSpace(s)
	s = strings.ReplaceAll(s, ",", "")
	s = strings.TrimSuffix(s, "%")
	if s == "" {
		return false
	}
	var f float64
	_, err := fmt.Sscanf(s, "%f", &f)
	return err == nil
}

// RenderRecordInspector renders the 2-column key-value record detail card (EXECUTION.md §3.3).
func RenderRecordInspector(columns []string, row []string, rowIndex, totalRows, width int) string {
	boxWidth := width - 6
	if boxWidth < 50 {
		boxWidth = 50
	}
	if boxWidth > 90 {
		boxWidth = 90
	}

	headerLeft := fmt.Sprintf("┌─ Order Details: Row %d of %d ", rowIndex+1, totalRows)
	headerRight := " [Esc] Close · [y] Copy ─┐"
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midFill < 2 {
		midFill = 2
	}

	var b strings.Builder
	b.WriteString(StyleMuted.Render(headerLeft + strings.Repeat("─", midFill) + headerRight))
	b.WriteString("\n")

	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", boxWidth-2))
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString("\n")

	// Split columns into two balanced columns (left col and right col)
	half := (len(columns) + 1) / 2
	leftCols := columns[:half]
	rightCols := columns[half:]

	for i := 0; i < half; i++ {
		leftKey := leftCols[i]
		leftVal := ""
		if i < len(row) {
			leftVal = row[i]
		}

		rightKey := ""
		rightVal := ""
		if i < len(rightCols) {
			rightKey = rightCols[i]
			if half+i < len(row) {
				rightVal = row[half+i]
			}
		}

		leftPair := fmt.Sprintf("  %-14s %s", StyleSecondary.Render(leftKey+":"), StylePrimary.Render(leftVal))
		rightPair := ""
		if rightKey != "" {
			rightPair = fmt.Sprintf("%-16s %s", StyleSecondary.Render(rightKey+":"), StylePrimary.Render(rightVal))
		}

		lineContent := fmt.Sprintf("%-38s %s", leftPair, rightPair)
		pad := boxWidth - 2 - lipgloss.Width(lineContent)
		if pad < 0 {
			pad = 0
		}

		b.WriteString(StyleMuted.Render("│"))
		b.WriteString(lineContent)
		b.WriteString(strings.Repeat(" ", pad))
		b.WriteString(StyleMuted.Render("│"))
		b.WriteString("\n")
	}

	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(strings.Repeat(" ", boxWidth-2))
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString("\n")

	// Key hints inside modal
	hints := "  [j/k] Next/Prev Row          [y] Copy JSON          [c] Copy SQL          [Esc]"
	padHints := boxWidth - 2 - lipgloss.Width(hints)
	if padHints < 0 {
		padHints = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(StyleMuted.Render(hints))
	b.WriteString(strings.Repeat(" ", padHints))
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString("\n")

	// Bottom border
	b.WriteString(StyleMuted.Render("└" + strings.Repeat("─", boxWidth-2) + "┘"))
	b.WriteString("\n")

	return b.String()
}

// RenderTable renders tabular SQL results as a whitespace-aligned table.
func RenderTable(columns []string, rows [][]string, maxRows int) string {
	return RenderTableWindow(columns, rows, 0, maxRows)
}

// RenderTableWindow renders a windowed slice of tabular results.
func RenderTableWindow(columns []string, rows [][]string, offset, limit int) string {
	g := NewGridModel(columns, rows, "plan")
	g.RowOffset = offset
	if limit > 0 {
		g.VisibleRows = limit
	}
	return g.Render(100)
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
