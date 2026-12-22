package agent

import (
	"context"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
	"topcoat/node/internal/voice"
)

// The voice side of the speed plan (D127): the warm dialogue worker, the GPU it takes, the
// inventory's voice section and the refusal when the GPU is missing.

// warmEngine is the dialogue engine with a warm worker (voice.Speech).
type warmEngine interface {
	Warm(ctx context.Context, model, voice string) error
	State() voice.DialogueState
	HoldsGPU() bool
	OnGPU() bool
	Installed() bool
	SetHooks(takeGPU func(ctx context.Context), changed func())
}

// installedReporter is an engine that says whether its build is there.
type installedReporter interface{ Installed() bool }

// transcriberSource is the capability that carries the speech-to-text engine.
type transcriberSource interface{ Transcriber() voice.Transcriber }

// hookVoice tells a new dialogue engine how to free the GPU, and both voice engines when to send the
// inventory: a state change of the dialogue, or extra voices whose installation ended.
func (a *Agent) hookVoice(reg *capability.Registry) {
	if reg == nil {
		return
	}
	report := func() {
		go func() {
			ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
			defer cancel()
			a.sendInventory(ctx)
		}()
	}
	if c, ok := reg.Get(CapVoiceSpeak); ok {
		if src, ok := c.(speakerSource); ok {
			if h, ok := src.Speaker().(interface{ SetChanged(func()) }); ok {
				h.SetChanged(report)
			}
		}
	}
	c, ok := reg.Get(CapVoiceDialogue)
	src, isSrc := c.(dialogueSource)
	if !ok || !isSrc {
		return
	}
	if w, ok := src.Dialoguer().(warmEngine); ok {
		w.SetHooks(a.giveGPUToVoice, report)
	}
}

// closeVoice lets the warm worker of a replaced registry's dialogue engine go (a new tools config
// made a new engine): the new one cannot see it, so it would start a second model on the card and
// let the node reload its residents next to it.
func closeVoice(reg *capability.Registry) {
	if c, ok := reg.Get(CapVoiceSpeak); ok { // the processes of the extra voices
		if src, ok := c.(speakerSource); ok {
			if cl, ok := src.Speaker().(interface{ Close() }); ok {
				cl.Close()
			}
		}
	}
	c, ok := reg.Get(CapVoiceDialogue)
	src, isSrc := c.(dialogueSource)
	if !ok || !isSrc {
		return
	}
	if cl, ok := src.Dialoguer().(interface{ Close() }); ok {
		cl.Close()
	}
}

// warmDialogueEngine is the engine when it can be kept warm.
func (a *Agent) warmDialogueEngine() warmEngine {
	a.mu.Lock()
	reg := a.caps
	a.mu.Unlock()
	if reg == nil {
		return nil
	}
	c, ok := reg.Get(CapVoiceDialogue)
	src, isSrc := c.(dialogueSource)
	if !ok || !isSrc || src.Dialoguer() == nil {
		return nil
	}
	w, _ := src.Dialoguer().(warmEngine)
	return w
}

// voiceHoldsGPU reports whether the dialogue's model holds the GPU (no reloads meanwhile).
func (a *Agent) voiceHoldsGPU() bool {
	w := a.warmDialogueEngine()
	return w != nil && w.HoldsGPU()
}

// giveGPUToVoice unloads the node's GPU model loads before a dialogue worker starts on the GPU, so
// the speech model finds the card free; residents come back once it lets the card go.
func (a *Agent) giveGPUToVoice(ctx context.Context) {
	_, _, r := a.config()
	if r == nil {
		return
	}
	loaded, err := r.Loaded(ctx)
	if err != nil {
		return
	}
	for _, l := range loaded {
		if l.Backend == protocol.BackendCPU {
			continue
		}
		if err := r.Unload(ctx, l.Name); err != nil {
			a.log.Warn("unload for the voice dialogue", "model", l.Name, "err", err)
			continue
		}
		a.forget(l.Name)
		a.press.GaveToVoice(l.Name, a.opts.Now())
		a.log.Info("model unloaded", "model", l.Name, "reason", "voice")
		a.emit(protocol.EventModelUnloaded, unloadedData(l, "voice"))
	}
	a.syncPressureState(ctx)
	a.sendHeartbeat(ctx)
}

// gpuMissing reports whether the dialogue would run on a GPU the node cannot see right now (a
// driver update without a reboot): it would fall back to the CPU, far too slow to talk.
func (a *Agent) gpuMissing(ctx context.Context, eng voice.Dialoguer) bool {
	w, ok := eng.(warmEngine)
	if !ok || !w.OnGPU() || a.opts.GPU == nil {
		return false
	}
	gctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	gpus, _ := a.opts.GPU.GPUs(gctx)
	return len(gpus) == 0
}

// warmDialogue loads the dialogue model ahead of a conversation (dialogue_warm, no answer).
func (a *Agent) warmDialogue(env protocol.Envelope) {
	var req protocol.DialogueWarm
	if err := env.DecodeBody(&req); err != nil {
		a.log.Warn("malformed dialogue_warm", "err", err)
		return
	}
	eng, perr := a.dialoguer()
	if perr != nil || a.isPaused() || a.isGaming() || a.press.Active(a.opts.Now()) {
		return // the GPU belongs to the person at the machine right now
	}
	w, ok := eng.(warmEngine)
	if !ok {
		return
	}
	go func() { //nolint:gosec // G118: the warm-up outlives the message that asked for it, like a conversation
		wctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
		defer cancel()
		if a.gpuMissing(wctx, eng) { // off the session's read loop: the GPU query may take seconds
			return
		}
		opts := a.dialogueVoice(wctx, eng, voice.DialogueOptions{Voice: req.Voice, Language: req.Language})
		if err := w.Warm(wctx, req.Model, opts.Voice); err != nil {
			a.log.Info("dialogue not warmed", "err", err)
		}
	}()
}

// voiceInfo is the inventory's voice section: the voice models and what runs now.
func (a *Agent) voiceInfo() *protocol.VoiceInfo {
	a.mu.Lock()
	reg := a.caps
	a.mu.Unlock()
	if reg == nil {
		return nil
	}
	info := &protocol.VoiceInfo{}
	if c, ok := reg.Get("voice.transcribe"); ok {
		if src, ok := c.(transcriberSource); ok && src.Transcriber() != nil {
			t := src.Transcriber()
			tr := &protocol.VoiceTranscribe{Engine: "whisper", Models: orEmpty(t.Models())}
			if r, ok := t.(installedReporter); ok {
				tr.Installed = r.Installed()
			}
			if b, ok := t.(interface{ Backend() string }); ok {
				tr.Backend = b.Backend()
			}
			info.Transcribe = tr
		}
	}
	if c, ok := reg.Get(CapVoiceSpeak); ok {
		if src, ok := c.(speakerSource); ok && src.Speaker() != nil {
			sp := &protocol.VoiceSpeak{Voices: orEmpty(src.Speaker().Voices())}
			if r, ok := src.Speaker().(installedReporter); ok {
				sp.Installed = r.Installed()
			}
			info.Speak = sp
		}
	}
	if c, ok := reg.Get(CapVoiceDialogue); ok {
		if src, ok := c.(dialogueSource); ok && src.Dialoguer() != nil {
			eng := src.Dialoguer()
			d := &protocol.VoiceDialogue{Models: orEmpty(eng.Models()), Voices: orEmpty(eng.Voices()), State: protocol.DialogueStateOff}
			if sp, ok := eng.(*voice.Speech); ok {
				d.Backend, d.Device, d.WarmTTLSeconds = sp.Backend, sp.Device, int(sp.WarmTTL/time.Second)
			}
			if w, ok := eng.(warmEngine); ok {
				d.Installed = w.Installed()
				st := w.State()
				d.State, d.Model, d.Voice = st.State, st.Model, st.Voice
				if !st.Since.IsZero() {
					d.Since = protocol.FormatTS(st.Since)
				}
				if !st.WarmUntil.IsZero() {
					d.WarmUntil = protocol.FormatTS(st.WarmUntil)
				}
			}
			info.Dialogue = d
		}
	}
	if info.Transcribe == nil && info.Speak == nil && info.Dialogue == nil {
		return nil
	}
	return info
}

func orEmpty(s []string) []string {
	if s == nil {
		return []string{}
	}
	return s
}

// clip cuts s to at most n bytes (a message field with a schema limit).
func clip(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n]
}
