package agent

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"slices"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/voice"
)

// CapVoiceDialogue is the capability the hub assigns to let a node hold live conversations (D127,
// #250). It is not invoked like the others: the conversation runs as a stream (dialogue_open,
// dialogue_audio, dialogue_hang_up from the hub; dialogue_frame, dialogue_end from the node).
const CapVoiceDialogue = "voice.dialogue"

// CapVoiceSpeak is text to speech (Piper); the live dialogue borrows its voices (D127 V1).
const CapVoiceSpeak = "voice.speak"

// dialogueSource is the capability that carries the engine (voice.RegisterDialogue).
type dialogueSource interface{ Dialoguer() voice.Dialoguer }

// speakerSource is the capability that carries the text to speech engine (voice.Register).
type speakerSource interface{ Speaker() voice.Speaker }

// voiceMaker makes a dialogue voice from a Piper voice (voice.Speech).
type voiceMaker interface {
	MakeVoice(ctx context.Context, name, language string, sp voice.Speaker) error
}

// dialogueVoice gives the conversation the voice the agent's answers are spoken in (D127 "One
// conversation" V1, #438): the Piper voice asked for, or the node's first Piper voice when none
// was, with its reference recording made on first use. Only where the hub assigned voice.speak
// to this node too; otherwise, or when the recording cannot be made, the options stay as they came
// (a voice the node lacks is refused by Open, none means the model's own).
func (a *Agent) dialogueVoice(ctx context.Context, eng voice.Dialoguer, opts voice.DialogueOptions) voice.DialogueOptions {
	cfg, _, _ := a.config()
	a.mu.Lock()
	reg := a.caps
	a.mu.Unlock()
	if cfg == nil || reg == nil || !slices.Contains(cfg.Capabilities, CapVoiceSpeak) {
		return opts
	}
	c, ok := reg.Get(CapVoiceSpeak)
	src, isSrc := c.(speakerSource)
	maker, canMake := eng.(voiceMaker)
	if !ok || !isSrc || !canMake || src.Speaker() == nil {
		return opts
	}
	sp := src.Speaker()
	name := opts.Voice
	if name == "" {
		piper := sp.Voices()
		if len(piper) == 0 {
			return opts
		}
		name = piper[0] // the default of voice.speak, so the agent's answers sound the same
	}
	if !slices.Contains(eng.Voices(), name) {
		if !slices.Contains(sp.Voices(), name) {
			return opts
		}
		if err := maker.MakeVoice(ctx, name, opts.Language, sp); err != nil {
			a.log.Warn("dialogue voice not made from Piper", "voice", name, "err", err)
			return opts
		}
	}
	opts.Voice = name
	return opts
}

// dialoguer returns the engine when the hub assigned voice.dialogue and this node offers it.
func (a *Agent) dialoguer() (voice.Dialoguer, *protocol.Error) {
	cfg, _, _ := a.config()
	a.mu.Lock()
	reg := a.caps
	a.mu.Unlock()
	if cfg == nil || reg == nil || !slices.Contains(cfg.Capabilities, CapVoiceDialogue) {
		return nil, errorf(protocol.ErrNotAllowed, "%s is not enabled on this node", CapVoiceDialogue)
	}
	c, ok := reg.Get(CapVoiceDialogue)
	src, isSrc := c.(dialogueSource)
	if !ok || !isSrc || src.Dialoguer() == nil {
		return nil, errorf(protocol.ErrNotImplemented, "this node offers no %s (switch on tools.voice.dialogue)", CapVoiceDialogue)
	}
	return src.Dialoguer(), nil
}

// startDialogue opens a conversation for a dialogue_open and relays its frames in the background.
func (a *Agent) startDialogue(ctx context.Context, s *session, env protocol.Envelope) {
	var req protocol.DialogueOpen
	if err := env.DecodeBody(&req); err != nil || req.StreamID == "" {
		a.log.Warn("malformed dialogue_open", "err", err)
		return
	}
	end := func(perr *protocol.Error) {
		a.sendProxy(s, protocol.TypeDialogueEnd, protocol.DialogueEnd{StreamID: req.StreamID, Error: perr})
	}
	eng, perr := a.dialoguer()
	switch {
	case perr != nil:
		end(perr)
		return
	case a.isPaused() || a.isGaming() || a.press.Active(a.opts.Now()):
		// the GPU belongs to the person at the machine right now (E2-05 B, E1-06)
		end(errorf(protocol.ErrBusy, "the node is busy (paused, gaming or yielded its VRAM)"))
		return
	case req.SampleRate < 8000 || req.SampleRate > 48000:
		end(errorf(protocol.ErrInvalidArgs, "sample_rate must be 8000..48000"))
		return
	}
	var opts voice.DialogueOptions
	if len(req.Options) > 0 {
		dec := json.NewDecoder(bytes.NewReader(req.Options))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&opts); err != nil {
			end(errorf(protocol.ErrInvalidArgs, "options: %v", err))
			return
		}
	}
	sctx, cancel := context.WithCancel(ctx)
	if !s.addStream(req.StreamID, cancel) {
		cancel()
		end(errorf(protocol.ErrBusy, "too many streams on this node"))
		return
	}
	s.actionsWG.Add(1)
	go func() {
		defer s.actionsWG.Done()
		defer s.removeStream(req.StreamID)
		defer cancel()
		// here, not in the session's read loop: the GPU query may run nvidia-smi and take seconds
		if a.gpuMissing(sctx, eng) {
			// a dialogue on the CPU is far too slow to talk (D127 speed plan): say why instead
			end(errorf(protocol.ErrGPUMissing, "the node sees no GPU right now (driver updated without a reboot?), and a conversation on the CPU is too slow"))
			return
		}
		opts = a.dialogueVoice(sctx, eng, opts)
		d, err := eng.Open(sctx, req.Model, req.SampleRate, opts)
		if err != nil {
			end(dialogueError(err))
			return
		}
		s.setDialogue(req.StreamID, d)
		defer s.setDialogue(req.StreamID, nil)
		a.relayDialogue(sctx, s, req.StreamID, d)
	}()
}

// relayDialogue sends the model's frames to the hub until the conversation ends; a closed session
// or a cancelled stream cancels it.
func (a *Agent) relayDialogue(ctx context.Context, s *session, id string, d voice.Dialogue) {
	stop := context.AfterFunc(ctx, d.Cancel)
	defer stop()
	first, lost := true, false
	for f := range d.Frames() {
		if lost {
			continue // drain until the conversation ended, so its reader never blocks
		}
		fr := protocol.DialogueFrame{StreamID: id, Seq: f.Seq, PCM: f.PCM, Text: f.Text}
		if first {
			fr.SampleRate, first = d.SampleRate(), false
		}
		if !a.sendProxy(s, protocol.TypeDialogueFrame, fr) {
			lost = true
			go d.Cancel() // the hub cannot hear it any more; Cancel waits for the end, so not here
		}
	}
	res := d.Wait()
	var perr *protocol.Error
	if res.Err != nil {
		perr = dialogueError(res.Err)
	}
	a.sendProxy(s, protocol.TypeDialogueEnd, protocol.DialogueEnd{StreamID: id, Frames: res.Frames, Error: perr})
}

func dialogueError(err error) *protocol.Error {
	switch {
	case errors.Is(err, context.Canceled):
		return errorf(protocol.ErrCanceled, "the conversation was cancelled")
	case errors.Is(err, voice.ErrBusy):
		return errorf(protocol.ErrBusy, "%v", err)
	case errors.Is(err, voice.ErrUnknownModel), errors.Is(err, voice.ErrVoice):
		return errorf(protocol.ErrInvalidArgs, "%v", err)
	case errors.Is(err, voice.ErrNotInstalled):
		return errorf(protocol.ErrNotImplemented, "%v", err)
	}
	return errorf(protocol.ErrRunnerError, "%v", err)
}

// dialogueAudio passes a piece of the person's audio to its conversation.
func (a *Agent) dialogueAudio(s *session, env protocol.Envelope) {
	var in protocol.DialogueAudio
	if err := env.DecodeBody(&in); err != nil {
		return
	}
	if d := s.dialogue(in.StreamID); d != nil {
		if err := d.Audio(in.Seq, in.PCM); err != nil {
			a.log.Debug("dialogue audio refused", "stream", in.StreamID, "err", err)
		}
	}
}

// dialogueHangUp ends a conversation once the model heard the audio sent.
func (a *Agent) dialogueHangUp(s *session, env protocol.Envelope) {
	var in protocol.DialogueHangUp
	if err := env.DecodeBody(&in); err != nil {
		return
	}
	if d := s.dialogue(in.StreamID); d != nil {
		_ = d.HangUp()
	}
}

func (s *session) setDialogue(id string, d voice.Dialogue) {
	s.streamsMu.Lock()
	defer s.streamsMu.Unlock()
	if d == nil {
		delete(s.dialogues, id)
		return
	}
	if s.dialogues == nil {
		s.dialogues = map[string]voice.Dialogue{}
	}
	s.dialogues[id] = d
}

func (s *session) dialogue(id string) voice.Dialogue {
	s.streamsMu.Lock()
	defer s.streamsMu.Unlock()
	return s.dialogues[id]
}
