let audio: AudioContext | undefined;

/** Two short notes, like the bell on a counter. Browsers stay silent until the first click. */
export function ring() {
  audio ??= new AudioContext();
  if (audio.state === "suspended") void audio.resume().catch(() => {});
  for (const [note, pitch] of [880, 1318].entries()) {
    const starts = audio.currentTime + note * 0.16;
    const tone = new OscillatorNode(audio, { type: "sine", frequency: pitch });
    const volume = new GainNode(audio, { gain: 0 });
    volume.gain.setValueAtTime(0, starts);
    volume.gain.linearRampToValueAtTime(0.25, starts + 0.01);
    volume.gain.exponentialRampToValueAtTime(0.001, starts + 0.5);
    tone.connect(volume).connect(audio.destination);
    tone.start(starts);
    tone.stop(starts + 0.5);
  }
}
