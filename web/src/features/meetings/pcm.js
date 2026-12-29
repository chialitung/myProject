// AudioContext resamples the selected device to 16 kHz.
class MeetingPCM extends AudioWorkletProcessor {
  constructor() {
    super()
    this.pcm = new Int16Array(6400)
    this.used = 0
    this.port.onmessage = () => {
      if (this.used) this.port.postMessage(this.pcm.slice(0, this.used))
      this.port.postMessage(null)
    }
  }
  process(inputs) {
    for (const value of inputs[0][0] || []) {
      this.pcm[this.used++] = Math.round(Math.min(32767, Math.max(-32768, value * 32768)))
      if (this.used === this.pcm.length) {
        this.port.postMessage(this.pcm)
        this.used = 0
      }
    }
    return true
  }
}
registerProcessor('meeting-pcm', MeetingPCM)
