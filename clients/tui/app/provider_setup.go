package app

import (
	"encoding/json"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

const newProvider = "+ Add an AI provider"
const envModels = "Environment models"

type savedProvider struct {
	Alias, Endpoint, Model string
	Protected              bool
}

type providerSetup struct {
	profiles                 map[string]savedProvider
	picker, catalog          *ModelPickerState
	fields                   []setupField
	profile                  savedProvider
	focus                    int
	message, request, action string
	confirm                  bool
}

func (p *providerSetup) profilesMenu(payload map[string]any) {
	var records []savedProvider
	raw, _ := json.Marshal(payload["profiles"])
	if err := json.Unmarshal(raw, &records); err != nil {
		p.message = "Could not read provider profiles. Press Esc to return."
		return
	}
	names := []string{}
	p.profiles = make(map[string]savedProvider)
	for _, saved := range records {
		marker := "  "
		if payload["active"] == saved.Alias {
			marker = "● "
		}
		row := marker + saved.Alias + "    " + saved.Model
		names = append(names, row)
		p.profiles[row] = saved
	}
	names = append(names, newProvider, envModels)
	p.picker = newPicker(names, "Models & providers", "Search saved providers or choose Add…")
}

func (p *providerSetup) edit(record savedProvider) {
	p.profile = record
	hint := "Paste a key · optional on loopback"
	if record.Protected {
		hint = "••••••••   Blank keeps the saved key"
	}
	p.fields = []setupField{
		newSetupField("Profile", record.Alias, "e.g. work or local"),
		newSetupField("API base", record.Endpoint, "HTTPS endpoint ending in /v1"),
		newSetupField("API key", "", hint),
		newSetupField("Model ID", record.Model, "Press F2 to browse or type a model ID"),
	}
	p.fields[2].input.EchoMode = textinput.EchoPassword
	p.fields[2].input.CharLimit = 2048
	p.focus = 0
	if record.Alias != "" {
		p.focus = 3
	}
	p.fields[p.focus].input.Focus()
	p.message = ""
	p.confirm = false
}

func (p *providerSetup) send(sess session.Session, action string) tea.Cmd {
	d := protocol.ProviderDraft{Action: action, Alias: p.profile.Alias}
	if len(p.fields) > 0 && action != "remove" {
		d.Alias = strings.TrimSpace(p.fields[0].input.Value())
		if p.profile.Alias != "" && d.Alias != p.profile.Alias {
			p.message = "Add a new provider to save a different name."
			return nil
		}
		if p.profile.Alias == "" && action == "save" {
			for _, entry := range p.profiles {
				if strings.EqualFold(entry.Alias, d.Alias) {
					p.message = "Profile already exists. Press Esc, select it and press Ctrl+E to edit."
					return nil
				}
			}
		}
		d.Endpoint = strings.TrimSpace(p.fields[1].input.Value())
		d.APIKey = p.fields[2].input.Value()
		d.Model = strings.TrimSpace(p.fields[3].input.Value())
	}
	id := generateID("frm")
	p.request, p.action, p.message = id, action, ""
	frame := &protocol.ProviderSetupFrame{
		SchemaVersion: protocol.ProtocolVersion, FrameID: id, Type: "provider_setup", Draft: d,
	}
	return func() tea.Msg {
		defer func() { frame.Draft.APIKey = "" }()
		return sendFrame(sess, frame)
	}
}

func (p *providerSetup) receive(payload map[string]any) {
	p.request = ""
	p.message, _ = payload["message"].(string)
	if _, ok := payload["profiles"]; ok {
		p.profilesMenu(payload)
		p.confirm = false
		p.fields = nil
	}
	if raw, ok := payload["models"].([]any); ok {
		options := []string{}
		for _, v := range raw {
			if id, ok := v.(string); ok && id != "" {
				options = append(options, id)
			}
		}
		if len(options) > 0 {
			p.catalog = newPicker(options, "Available models", "Filter catalog…")
		}
	}
}

func (p *providerSetup) move(n int) tea.Cmd {
	p.fields[p.focus].input.Blur()
	p.focus = (n + len(p.fields)) % len(p.fields)
	return p.fields[p.focus].input.Focus()
}

func (p *providerSetup) update(msg tea.Msg, key string, sess session.Session) (bool, tea.Cmd) {
	if p.request != "" {
		return key == "esc" && (p.action == "list" || p.action == "fetch"), nil
	}
	if p.confirm {
		p.confirm = false
		if key == "y" {
			return false, p.send(sess, "remove")
		}
		return false, nil
	}
	if p.catalog != nil {
		name, closed, cmd := p.catalog.Update(msg)
		if closed {
			p.catalog = nil
		}
		if name != "" {
			p.fields[3].input.SetValue(name)
			return false, p.move(3)
		}
		return false, cmd
	}
	if len(p.fields) == 0 {
		if key == "esc" {
			return true, nil
		}
		if key == "ctrl+n" || p.picker == nil {
			p.edit(savedProvider{})
			return false, nil
		}
		if key == "ctrl+e" || key == "ctrl+d" {
			if p.picker.SelectedIndex < len(p.picker.FilteredIndices) {
				name := p.picker.AllModels[p.picker.FilteredIndices[p.picker.SelectedIndex]]
				if entry, ok := p.profiles[name]; ok {
					if key == "ctrl+d" {
						p.profile = entry
						p.confirm = true
					} else {
						p.edit(entry)
					}
					return false, nil
				}
			}
			p.message = "Choose a saved profile to edit or remove."
			return false, nil
		}
		chosen, closed, cmd := p.picker.Update(msg)
		switch chosen {
		case newProvider:
			p.edit(savedProvider{})
		case envModels:
			return true, func() tea.Msg { return showEnvironmentModels{} }
		case "":
			return closed, cmd
		default:
			if item, ok := p.profiles[chosen]; ok {
				p.profile = item
				return false, p.send(sess, "use")
			}
		}
		return false, nil
	}
	switch key {
	case "esc":
		p.fields = nil
		p.message = ""
		return p.picker == nil, nil
	case "ctrl+s":
		return false, p.send(sess, "save")
	case "f4":
		return false, p.send(sess, "local")
	case "f2":
		return false, p.send(sess, "fetch")
	case "tab", "down":
		return false, p.move(p.focus + 1)
	case "shift+tab", "up":
		return false, p.move(p.focus - 1)
	case "ctrl+u":
		if p.profile.Alias != "" && p.focus == 0 {
			return false, nil
		}
		p.fields[p.focus].input.Reset()
		return false, nil
	case "ctrl+v":
		if p.profile.Alias != "" && p.focus == 0 {
			return false, nil
		}
		target := &p.fields[p.focus]
		return false, func() tea.Msg { return setupClipboardMsg{field: target, contents: textinput.Paste()} }
	case "enter":
		if p.focus == 3 {
			if strings.TrimSpace(p.fields[3].input.Value()) == "" {
				return false, p.send(sess, "fetch")
			}
			return false, p.send(sess, "save")
		}
		return false, p.move(p.focus + 1)
	}
	if p.profile.Alias != "" && p.focus == 0 {
		return false, nil
	}
	var cmd tea.Cmd
	p.fields[p.focus].input, cmd = p.fields[p.focus].input.Update(msg)
	return false, cmd
}

type showEnvironmentModels struct{}

func (p *providerSetup) render(width, height int) string {
	if p.catalog != nil {
		return p.catalog.render(width, height)
	}
	w := min(83, max(14, width-2))
	if height < 10 || w < 30 {
		return "Provider setup · resize\nEsc  Back"
	}
	if p.confirm {
		return StyleWarning.Render("Remove "+p.profile.Alias+" and its saved key?") + "\nY  Remove   Any other key  Cancel"
	}
	lines := []string{}
	if len(p.fields) == 0 && p.picker != nil {
		hint := "  Ctrl+N Add"
		if len(p.profiles) > 0 {
			hint += "   Ctrl+E Edit   Ctrl+D Delete"
		}
		lines = append(lines, p.picker.render(w, height-3), StyleMuted.Render(ansi.Truncate(hint, w, "…")))
	} else if len(p.fields) > 0 {
		title := "Add AI provider"
		if p.profile.Alias != "" {
			title = "Edit AI provider"
		}
		lines = append(lines, StylePlan.Render(title+"  /  OpenAI-compatible"), "")
		for i, item := range p.fields {
			item.input.SetWidth(max(5, w-20))
			icon := "  "
			if i == p.focus {
				icon = StylePlan.Render("> ")
			}
			lines = append(lines, icon+StyleSecondary.Render(item.label+strings.Repeat(" ", 12-len(item.label)))+item.input.View())
		}
		lines = append(lines, "", StyleMuted.Render("F2 Browse models   Ctrl+S Save   F4 Use once"),
			StyleMuted.Render("Tab Next   Ctrl+U Clear   Esc Back"))
	}
	if p.request != "" {
		hint := "Opening the OS credential store…"
		if p.action == "list" {
			hint = "Loading providers…"
		}
		if p.action == "fetch" {
			hint = "Fetching models…  Esc Back"
		}
		lines = append(lines, StylePlan.Render(hint))
	} else if p.message != "" {
		for _, line := range strings.Split(ansi.Wrap(displayText(p.message), w, ""), "\n") {
			lines = append(lines, StyleWarning.Render(line))
		}
	}
	if len(p.fields) == 0 {
		return strings.Join(lines, "\n")
	}
	for i, line := range lines {
		if !strings.Contains(line, "\n") {
			lines[i] = ansi.Truncate(line, w-4, "…")
		}
	}
	return lipgloss.NewStyle().Border(lipgloss.NormalBorder()).BorderForeground(ColorPlan).
		Padding(0, 1).Width(w).Render(strings.Join(lines, "\n"))
}
