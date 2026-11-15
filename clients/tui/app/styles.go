package app

import (
	"image/color"

	"charm.land/lipgloss/v2"
)

var (
	// Backgrounds & Surface
	BgTerminal  = lipgloss.Color("#0A0C10") // Deep obsidian dark canvas
	BgContainer = lipgloss.Color("#161616") // Subtle dark card surface (Prompt & Input)
	BgOverlay   = lipgloss.Color("#1A1D24") // Modal inspector surface

	// Typographic Ramps
	FgPrimary   = lipgloss.Color("#F0F6FC") // Crisp off-white (headings, values, active SQL)
	FgSecondary = lipgloss.Color("#8B949E") // Muted steel (subtitles, column headers)
	FgMuted     = lipgloss.Color("#484F58") // Dim slate (line numbers, rules, shortcuts)

	// Mode-Specific Accents (Dynamic Left Spine ▌)
	ColorPlan  = lipgloss.Color("#F59E0B") // Warm Amber (Safe, Read-Only Analysis)
	ColorBuild = lipgloss.Color("#58A6FF") // Electric Cornflower Blue (Mutations & DDL)

	// Semantic Status Indicators
	ColorSuccess = lipgloss.Color("#3FB950") // Emerald Mint (Active connection dot, ● active)
	ColorWarning = lipgloss.Color("#D29922") // Warm Amber (max effort badge, ▲ pending)
	ColorNeutral = lipgloss.Color("#8B949E") // Muted Steel (○ completed)
	ColorDanger  = lipgloss.Color("#F85149") // Coral Red (destructive challenge gates, errors)

	// SQL Syntax Highlighting
	SqlKeyword    = lipgloss.Color("#79C0FF") // Electric Cyan (SELECT, FROM, JOIN, ON, WHERE)
	SqlIdentifier = lipgloss.Color("#F0F6FC") // Crisp Off-White (table, column names)
	SqlFunction   = lipgloss.Color("#FFA657") // Warm Amber (COUNT, SUM, AVG)
	SqlLiteral    = lipgloss.Color("#7EE787") // Mint Green ('US', 2026)
	SqlComment    = lipgloss.Color("#484F58") // Dim Slate (-- comment)

	// Common Typographic Styles
	StylePrimary       = lipgloss.NewStyle().Foreground(FgPrimary)
	StylePrimaryBold   = lipgloss.NewStyle().Foreground(FgPrimary).Bold(true)
	StyleSecondary     = lipgloss.NewStyle().Foreground(FgSecondary)
	StyleSecondaryBold = lipgloss.NewStyle().Foreground(FgSecondary).Bold(true)
	StyleMuted         = lipgloss.NewStyle().Foreground(FgMuted)
	StylePlan          = lipgloss.NewStyle().Foreground(ColorPlan).Bold(true)
	StyleBuild         = lipgloss.NewStyle().Foreground(ColorBuild).Bold(true)
	StyleSuccess       = lipgloss.NewStyle().Foreground(ColorSuccess)
	StyleWarning       = lipgloss.NewStyle().Foreground(ColorWarning)
	StyleDanger        = lipgloss.NewStyle().Foreground(ColorDanger)

	textStyle = StylePrimary
	boldStyle = StylePrimaryBold
)

// AccentColor returns the mode accent color (Warm Amber for plan, Electric Blue for build).
func AccentColor(mode string) color.Color {
	if mode == "build" {
		return ColorBuild
	}
	return ColorPlan
}

// AccentStyle returns the mode style.
func AccentStyle(mode string) lipgloss.Style {
	if mode == "build" {
		return StyleBuild
	}
	return StylePlan
}
