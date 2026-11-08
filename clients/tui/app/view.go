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

	boldStyle = lipgloss.NewStyle().
			Foreground(lipgloss.Color("255")).
			Bold(true)

	selectedCardStyle = lipgloss.NewStyle().
				Foreground(lipgloss.Color("255")).
				Bold(true)
)

// View renders the complete terminal UI screen for the Bubble Tea runtime.
func (m Model) View() tea.View {
	width := m.Width
	if width <= 0 {
		width = 80
	}

	separator := strings.Repeat("-", width)

	var b strings.Builder

	// 1. Two-axis status line at top (D-115) with narrow terminal wrapping (Packet 10.10)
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

	// 2. Active multi-step plan section (if plan exists)
	if len(m.ActivePlan) > 0 {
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
			b.WriteString(textStyle.Render(fmt.Sprintf("  [%d/%d] %s %s\n",
				step.Index, len(m.ActivePlan), symbol, step.Description)))
		}
		b.WriteString(separator)
		b.WriteString("\n")
	}

	// 3. State notification banner (if connecting or disconnected)
	switch m.State {
	case StateConnecting:
		b.WriteString(textStyle.Render("Connecting to core UI server...\n"))
	case StateInFlight:
		b.WriteString(boldStyle.Render(fmt.Sprintf("[STATUS: RUNNING turn %s]\n", m.ActiveTurnID)))
	case StateDisconnected:
		b.WriteString(boldStyle.Render("[STATUS: DISCONNECTED]\n"))
	}

	// 4. Transcript Cards
	if len(m.Cards) == 0 && m.State == StateConnected {
		b.WriteString(textStyle.Render("Session ready. Type a SQL query, prompt, or command.\n"))
	} else {
		// Render visible window of cards
		startCard := 0
		if len(m.Cards) > 8 {
			startCard = len(m.Cards) - 8
		}

		for idx := startCard; idx < len(m.Cards); idx++ {
			card := m.Cards[idx]
			isSelected := (idx == m.SelectedCard)

			prefix := "  "
			if isSelected {
				prefix = "> "
			}

			// Packet 10.13(a): "a separator line before and after every AI response, except that the trailing line is omitted when the response is a clarifying question"
			if card.Type == CardAIResponse {
				b.WriteString(separator)
				b.WriteString("\n")
			}

			// Card header and summary
			expandMarker := ""
			if card.Type == CardTable || card.Type == CardDiff || card.Type == CardSourceDiff || card.Type == CardPlan {
				if card.Expanded {
					expandMarker = "[-] "
				} else {
					expandMarker = "[+] "
				}
			}

			headerLine := fmt.Sprintf("%s%s%s %s", prefix, expandMarker, card.Header, card.Summary)
			if isSelected {
				b.WriteString(selectedCardStyle.Render(headerLine))
			} else {
				b.WriteString(textStyle.Render(headerLine))
			}
			b.WriteString("\n")

			// Expanded details
			if card.Expanded {
				switch card.Type {
				case CardTable:
					tableStr := RenderTableWindow(card.Columns, card.Rows, card.TableOffset, 10)
					b.WriteString(textStyle.Render(tableStr))
				case CardDiff, CardSourceDiff:
					oldLabel := "target.old"
					newLabel := "target.new"
					if card.Type == CardSourceDiff {
						oldLabel = card.Header + " (current)"
						newLabel = card.Header + " (updated)"
					}
					diffStr := RenderDiff(oldLabel, newLabel, card.Additions, card.Deletions)
					b.WriteString(textStyle.Render(diffStr))
				default:
					if card.Details != "" {
						b.WriteString(textStyle.Render(fmt.Sprintf("    %s\n", card.Details)))
					}
				}
			}

			// Trailing separator for AI response (omitted for clarifying questions per Packet 10.13(a))
			if card.Type == CardAIResponse && !card.IsClarify {
				b.WriteString(separator)
				b.WriteString("\n")
			}
		}
	}

	// 4b. Active Approval Dialog (Packet 10.8)
	if m.State == StateAwaitingApproval && m.PendingApproval != nil {
		b.WriteString("\n")
		b.WriteString(m.PendingApproval.Render(width))
		b.WriteString("\n")
	}

	// 4c. Active Model Picker or Connection Form (Packet 10.9)
	if m.ActiveModelPicker != nil {
		b.WriteString("\n")
		b.WriteString(m.ActiveModelPicker.Render(width))
		b.WriteString("\n")
	} else if m.ActiveConnectionForm != nil {
		b.WriteString("\n")
		b.WriteString(m.ActiveConnectionForm.Render(width))
		b.WriteString("\n")
	}

	// 4d. Active Clarification Dialog with arrow-key options (Packet 10.13(e),(f))
	if m.ActiveClarification != nil {
		b.WriteString("\n")
		b.WriteString(m.ActiveClarification.Render(width))
		b.WriteString("\n")
	}

	// 5. Outcome message / "anything else?" prompt ending (Packet 10.13(b))
	if m.OutcomeMessage != "" {
		b.WriteString("\n")
		b.WriteString(boldStyle.Render(m.OutcomeMessage))
		b.WriteString("\n")
	}

	// 6. Prompt and input area
	b.WriteString("\n")
	b.WriteString(separator)
	b.WriteString("\n")

	if m.InFlightTurn {
		b.WriteString(textStyle.Render(fmt.Sprintf("> [executing %s...] (ctrl+c: cancel)\n", m.ActiveTurnID)))
	} else if m.State == StateDisconnected {
		b.WriteString(textStyle.Render("> (session closed — press q or ctrl+c to exit)\n"))
	} else {
		// Active interactive input
		b.WriteString(boldStyle.Render("> "))
		b.WriteString(m.Input.View())
		b.WriteString("\n")
		b.WriteString(textStyle.Render("  (enter: submit | up/down: cards | space: expand | ctrl+c: quit)\n"))
	}

	v := tea.NewView(b.String())
	v.AltScreen = false
	return v
}
