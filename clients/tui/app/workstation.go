package app

import (
	"fmt"
	"regexp"
	"strings"

	"charm.land/lipgloss/v2"
)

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
	case m.ActiveProfilePicker != nil:
		raw = m.ActiveProfilePicker.Render(boxWidth)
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
	if m.LastPrompt != "" {
		return m.LastPrompt
	}
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimPrefix(card.Header, "> ")
			return strings.TrimSpace(txt)
		}
	}
	return ""
}

// findLatestSQLCode returns the SQL statement associated with the active workstation view.
func (m Model) findLatestSQLCode() string {
	if m.LastSQL != "" {
		return m.LastSQL
	}
	if m.EngineName != "" {
		return ""
	}
	prompt := m.findLatestUserPrompt()
	words := strings.Fields(prompt)
	if len(words) > 0 {
		switch strings.ToUpper(words[0]) {
		case "SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP", "MERGE":
			return prompt
		}
	}
	return ""
}

var sqlDisplayToken = regexp.MustCompile(`'(?:''|[^'])*'|"(?:""|[^"])*"|[A-Za-z_][A-Za-z_0-9]*`)

// highlightSQL formats SQL code with 2-digit dim slate line gutters and keyword syntax highlighting.
func highlightSQL(sqlText string) []string {
	lines := strings.Split(sqlText, "\n")
	var out []string
	for i, line := range lines {
		gutter := fmt.Sprintf("%02d  ", i+1)
		styledGutter := StyleMuted.Render(gutter)

		var styled strings.Builder
		styled.WriteString(styledGutter)
		last := 0
		for _, span := range sqlDisplayToken.FindAllStringIndex(line, -1) {
			styled.WriteString(line[last:span[0]])
			word := line[span[0]:span[1]]
			last = span[1]
			switch strings.ToUpper(word) {
			case "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "ON",
				"GROUP", "BY", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "ALL", "INSERT",
				"INTO", "VALUES", "UPDATE", "SET", "DELETE", "CREATE", "TABLE", "DROP", "ALTER",
				"AS", "AND", "OR", "NOT", "IN", "IS", "NULL", "DESC", "ASC", "WITH", "BEGIN", "COMMIT":
				styled.WriteString(lipgloss.NewStyle().Foreground(SqlKeyword).Bold(true).Render(word))
			case "COUNT", "SUM", "AVG", "MIN", "MAX", "MEDIAN", "COALESCE", "ROUND":
				styled.WriteString(lipgloss.NewStyle().Foreground(SqlFunction).Render(word))
			default:
				if word[0] == '\'' || word[0] == '"' {
					styled.WriteString(lipgloss.NewStyle().Foreground(SqlLiteral).Render(word))
				} else {
					styled.WriteString(word)
				}
			}
		}
		styled.WriteString(line[last:])
		out = append(out, styled.String())
	}
	return out
}
