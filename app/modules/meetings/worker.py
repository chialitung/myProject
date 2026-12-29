"""Private CPU worker. stdin carries framed PCM, stdout carries one JSON line per frame."""
import json
import struct
import sys

import numpy as np
import sherpa_onnx as sherpa

RATE = 16000


class Recognizer:
    def __init__(self):
        self.asr = sherpa.OnlineRecognizer.from_transducer(
            tokens="tokens.txt", encoder="encoder-epoch-99-avg-1.int8.onnx",
            decoder="decoder-epoch-99-avg-1.onnx", joiner="joiner-epoch-99-avg-1.int8.onnx",
            num_threads=2, enable_endpoint_detection=True,
        )
        self.extractor = sherpa.SpeakerEmbeddingExtractor(
            sherpa.SpeakerEmbeddingExtractorConfig(model="speaker.onnx", num_threads=2)
        )
        self.reset()

    def reset(self):
        self.voices = []
        self.start = 0
        self.samples = bytearray()
        self.stream = self.asr.create_stream()

    def speaker(self, pcm):
        # Discard quiet leading/trailing frames before comparing voice embeddings.
        frames = pcm[:len(pcm) // 320 * 320].reshape(-1, 320)
        loud = np.flatnonzero(np.max(np.abs(frames), axis=1) > 0.008)
        if len(loud) < 40:
            return 0
        stream = self.extractor.create_stream()
        stream.accept_waveform(RATE, pcm[loud[0]*320:(loud[-1]+1)*320])
        stream.input_finished()
        if not self.extractor.is_ready(stream):
            return 0
        v = np.array(self.extractor.compute(stream))
        v /= max(np.linalg.norm(v), 1e-10)
        scores = [float(v @ other) for other in self.voices]
        if scores and max(scores) >= 0.45:
            return int(np.argmax(scores)) + 1
        if len(loud) < 65 or (scores and max(scores) > 0.33):
            return 0
        self.voices.append(v)
        return len(self.voices)

    def feed(self, data):
        self.samples.extend(data)
        if data:
            self.stream.accept_waveform(RATE, np.frombuffer(data, '<i2').astype('f') / 32768)
        if not data or len(self.samples) >= RATE * 8:
            self.stream.accept_waveform(RATE, np.zeros(RATE, 'f'))
            self.stream.input_finished()
        while self.asr.is_ready(self.stream):
            self.asr.decode_stream(self.stream)
        text = self.asr.get_result(self.stream).strip()
        end = self.start + len(self.samples) // 2
        final = not data or self.asr.is_endpoint(self.stream) or len(self.samples) >= RATE * 8
        voice = 0
        if text and final:
            voice = self.speaker(np.frombuffer(self.samples, '<i2').astype('f') / 32768)
        result = dict(start=self.start, end=end, text=text, speaker=voice, final=final)
        if final:
            self.samples.clear()
            self.start = end
            self.stream = self.asr.create_stream()
        return result


if __name__ == "__main__":
    recognizer = Recognizer()
    print('{}', flush=True)
    while header := sys.stdin.buffer.read(4):
        size, = struct.unpack('<i', header)
        if size == -1:
            recognizer.reset()
            reply = {}
        else:
            reply = recognizer.feed(sys.stdin.buffer.read(size))
        print(json.dumps(reply, ensure_ascii=False), flush=True)
