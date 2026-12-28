/**
 * Pure PCM sample conversion, silence-padded chunk stitching, and RIFF WAV
 * encoding helpers for in-browser Kokoro ONNX neural TTS.
 */

export const CHUNK_SILENCE_MS = 90;

export function toFloat32Samples(generated) {
  return generated?.audio instanceof Float32Array
    ? generated.audio
    : new Float32Array(generated?.audio || []);
}

export function stitchAudioChunks(chunkResults) {
  if (chunkResults.length === 1) return chunkResults[0];
  const sampleRate = Number(chunkResults[0]?.sampling_rate) || 24000;
  const gapSamples = Math.max(0, Math.round((sampleRate * CHUNK_SILENCE_MS) / 1000));
  const arrays = chunkResults.map(toFloat32Samples);
  const totalSamples = arrays.reduce((sum, arr) => sum + arr.length, 0)
    + gapSamples * Math.max(0, arrays.length - 1);
  const stitched = new Float32Array(totalSamples);
  let offset = 0;
  for (let i = 0; i < arrays.length; i += 1) {
    stitched.set(arrays[i], offset);
    offset += arrays[i].length;
    if (i < arrays.length - 1) offset += gapSamples;
  }
  return { audio: stitched, sampling_rate: sampleRate };
}

export function encodePcmToWav(float32Samples, sampleRate) {
  const numSamples = float32Samples.length;
  const bytesPerSample = 2;
  const dataSize = numSamples * bytesPerSample;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i += 1) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * bytesPerSample, true);
  view.setUint16(32, bytesPerSample, true);
  view.setUint16(34, 16, true); // Bits per sample
  writeStr(36, 'data');
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const clamped = Math.max(-1, Math.min(1, float32Samples[i] || 0));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}
