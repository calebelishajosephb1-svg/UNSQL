package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestModelPickerFixed7RowsAndScrollPosition(t *testing.T) {
	// 8 models available
	models := []string{
		"model_1", "model_2", "model_3", "model_4",
		"model_5", "model_6", "model_7", "model_8",
	}

	picker := NewModelPickerState(models)
	if picker.VisibleRows != 7 {
		t.Fatalf("expected 7 visible rows per Packet 10.13(d), got %d", picker.VisibleRows)
	}

	// Initial render
	rendered1 := picker.Render(80)
	if !strings.Contains(rendered1, "Scroll: [1-7 of 8]") {
		t.Fatalf("expected scroll position [1-7 of 8], got:\n%s", rendered1)
	}
	if !strings.Contains(rendered1, "> [1/8] model_1") {
		t.Fatalf("expected model_1 selected:\n%s", rendered1)
	}
	if strings.Contains(rendered1, "model_8") {
		t.Fatalf("model_8 should not be visible in first 7 rows:\n%s", rendered1)
	}

	// Scroll down 7 times to reach row 8
	for i := 0; i < 7; i++ {
		_, _, _ = picker.Update(tea.KeyPressMsg{Code: tea.KeyDown})
	}

	rendered2 := picker.Render(80)
	if !strings.Contains(rendered2, "Scroll: [2-8 of 8]") {
		t.Fatalf("expected scroll position [2-8 of 8], got:\n%s", rendered2)
	}
	if !strings.Contains(rendered2, "> [8/8] model_8") {
		t.Fatalf("expected model_8 selected after scrolling down:\n%s", rendered2)
	}
}

func TestModelPickerSearchFiltering(t *testing.T) {
	models := []string{
		"nvidia/nemotron-3-ultra-550b-a55b",
		"stepfun-ai/step-5-preview",
		"poolside/laguna-xs-2.1",
		"dots-studio/dots-3-note-preview:free",
	}

	picker := NewModelPickerState(models)

	// Filter for "free"
	picker.FilterInput.SetValue("free")
	picker.refilter()

	if len(picker.FilteredIndices) != 1 {
		t.Fatalf("expected 1 filtered model for 'free', got %d", len(picker.FilteredIndices))
	}

	rendered := picker.Render(80)
	if !strings.Contains(rendered, "dots-studio/dots-3-note-preview:free") {
		t.Fatalf("expected dots-studio model to be visible:\n%s", rendered)
	}
	if strings.Contains(rendered, "nvidia/nemotron") {
		t.Fatalf("nvidia model should be filtered out:\n%s", rendered)
	}

	// Hit enter to select filtered model
	selected, closed, _ := picker.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !closed {
		t.Fatal("expected picker to close after enter")
	}
	if selected != "dots-studio/dots-3-note-preview:free" {
		t.Fatalf("expected selected model dots-studio, got %s", selected)
	}
}

func TestStatePreservingModelSwitch(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.DatabaseName = "production_analytics.db"
	m.EngineName = "sqlite"
	m.Mode = "build"
	m.AccessLevel = "unrestricted (operator)"
	m.ActiveModel = "nvidia/nemotron-3-ultra-550b-a55b"
	m.ActivePlan = []PlanStep{
		{Index: 1, Description: "Existing plan step", Status: "DONE"},
	}
	m.Cards = append(m.Cards, Card{
		ID:      "card_hist",
		Type:    CardEvent,
		Header:  "[HISTORY]",
		Summary: "Existing history item",
	})

	// Open model picker
	m.ActiveModelPicker = NewModelPickerState(nil)

	// Select model #2 ("stepfun-ai/step-5-preview")
	m.ActiveModelPicker.SelectedIndex = 1

	// Send enter to model
	updatedM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("expected cmd on model selection")
	}

	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	switchFrame := sent[0].(*protocol.SwitchModelFrame)
	if switchFrame.Model != "stepfun-ai/step-5-preview" {
		t.Fatalf("expected switched model stepfun-ai/step-5-preview, got %s", switchFrame.Model)
	}

	model := updatedM.(Model)
	if model.ActiveModelPicker != nil {
		t.Fatal("expected model picker to close after selection")
	}

	// STATE PRESERVATION CHECKS:
	// Active model changed:
	if model.ActiveModel != "stepfun-ai/step-5-preview" {
		t.Fatalf("expected ActiveModel stepfun-ai/step-5-preview, got %s", model.ActiveModel)
	}
	// Connection, Database, Engine, Mode, AccessLevel, Plan, Cards MUST be preserved:
	if model.DatabaseName != "production_analytics.db" {
		t.Fatalf("database state corrupted: %s", model.DatabaseName)
	}
	if model.EngineName != "sqlite" {
		t.Fatalf("engine state corrupted: %s", model.EngineName)
	}
	if model.Mode != "build" {
		t.Fatalf("mode state corrupted: %s", model.Mode)
	}
	if len(model.ActivePlan) != 1 || model.ActivePlan[0].Description != "Existing plan step" {
		t.Fatalf("plan state corrupted: %+v", model.ActivePlan)
	}
	if len(model.Cards) < 2 || model.Cards[0].Summary != "Existing history item" {
		t.Fatalf("history cards corrupted: %+v", model.Cards)
	}
}

func TestConnectionFormSecretRefEnforcement(t *testing.T) {
	form := NewConnectionFormState("postgres", "customer_data")

	// 1. User enters raw plaintext password
	form.SecretRefInput.SetValue("my_secret_password_123")
	_, closed, _ := form.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if closed {
		t.Fatal("form must NOT submit when raw password is entered (D-33)")
	}
	if form.ErrorMessage == "" || !strings.Contains(form.ErrorMessage, "D-33") {
		t.Fatalf("expected error message citing D-33, got: %s", form.ErrorMessage)
	}

	// 2. User enters valid env reference
	form.SecretRefInput.SetValue("env:UNSQL_PG_PASSWORD")
	cfg, closed2, _ := form.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !closed2 {
		t.Fatal("form should submit when valid env reference is entered")
	}
	if cfg == nil {
		t.Fatal("expected non-nil ConnectionConfig")
	}
	if cfg.SecretRef == nil || *cfg.SecretRef != "env:UNSQL_PG_PASSWORD" {
		t.Fatalf("expected SecretRef env:UNSQL_PG_PASSWORD, got %v", cfg.SecretRef)
	}

	// 3. Verify zero plaintext secret fields invariant
	if err := ValidateZeroSecretFields(cfg); err != nil {
		t.Fatalf("zero secret check failed: %v", err)
	}
}
