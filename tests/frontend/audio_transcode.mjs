/**
 * 行为测试：语音上传前的音频预处理（`utils/audioTranscode.ts`）。
 *
 * 背景：Chrome / Edge 的 MediaRecorder 默认产出 webm，而上游网关要按音频时长计费，
 * 缺 EBML 解析器时直接 500（实测报错 `count_token_failed: webm duration parsing
 * requires full EBML parser`）。同一份音频转 wav / m4a 立刻 200，所以前端必须在
 * 上传前把 webm 转成 16kHz 单声道 PCM16 WAV。
 *
 * 这里用 ts_module_loader 加载真实模块（不复制逻辑），锁住：
 * 1. 只有 webm 需要转码，m4a / wav 原样直传（Safari 走 audio/mp4，不能白白多转一次）；
 * 2. WAV 头字段逐个正确（RIFF/WAVE/fmt/data、PCM、单声道、采样率、位深、长度）；
 * 3. 采样量化与夹紧正确（超出 [-1, 1] 不能回绕成反相爆音）。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const { encodeWavFromFloat32, needsWavTranscode, TRANSCODE_TARGET_SAMPLE_RATE } = loadModule(
  'frontend/src/utils/audioTranscode.ts',
);

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  if (actual !== expected) failures.push(`${name} —— 期望 ${expected}，实际 ${actual}`);
};

// 1. 只有 webm 需要转码
eq('audio/webm 需转码', needsWavTranscode('audio/webm'), true);
eq('webm + codecs 参数需转码', needsWavTranscode('audio/webm;codecs=opus'), true);
eq('video/webm 需转码', needsWavTranscode('video/webm'), true);
eq('audio/mp4 不转码（Safari 直传）', needsWavTranscode('audio/mp4'), false);
eq('audio/wav 不转码', needsWavTranscode('audio/wav'), false);
eq('空 MIME 不转码', needsWavTranscode(''), false);
eq('undefined 不转码', needsWavTranscode(undefined), false);

// 2. 采样率常量
eq('目标采样率 16kHz', TRANSCODE_TARGET_SAMPLE_RATE, 16000);

// 3. WAV 头字段
const samples = new Float32Array([0, 0.5, -0.5, 1, -1]);
const wav = encodeWavFromFloat32(samples, 16000);
const view = new DataView(wav.buffer, wav.byteOffset, wav.byteLength);
const ascii = (offset, length) =>
  String.fromCharCode(...Array.from({ length }, (_, i) => view.getUint8(offset + i)));

const dataSize = samples.length * 2;
eq('总长度 = 44 + data', wav.byteLength, 44 + dataSize);
eq('RIFF 标识', ascii(0, 4), 'RIFF');
eq('RIFF 块长度', view.getUint32(4, true), 36 + dataSize);
eq('WAVE 标识', ascii(8, 4), 'WAVE');
eq('fmt 块标识', ascii(12, 4), 'fmt ');
eq('fmt 块长度 16', view.getUint32(16, true), 16);
eq('PCM 格式码 1', view.getUint16(20, true), 1);
eq('单声道 1', view.getUint16(22, true), 1);
eq('采样率 16000', view.getUint32(24, true), 16000);
eq('字节率 = 采样率 × 2', view.getUint32(28, true), 32000);
eq('块对齐 2', view.getUint16(32, true), 2);
eq('位深 16', view.getUint16(34, true), 16);
eq('data 标识', ascii(36, 4), 'data');
eq('data 长度', view.getUint32(40, true), dataSize);

// 4. 采样量化：0 → 0，±0.5 → ∓16384/16383，±1 → 满量程
eq('0 采样', view.getInt16(44, true), 0);
eq('0.5 采样', view.getInt16(46, true), 16383);
eq('-0.5 采样', view.getInt16(48, true), -16384);
eq('+1 采样 = 32767', view.getInt16(50, true), 32767);
eq('-1 采样 = -32768', view.getInt16(52, true), -32768);

// 5. 越界夹紧：不能回绕成反相爆音
const clipped = encodeWavFromFloat32(new Float32Array([2, -2]), 16000);
const clippedView = new DataView(clipped.buffer, clipped.byteOffset, clipped.byteLength);
eq('+2 夹紧到 32767', clippedView.getInt16(44, true), 32767);
eq('-2 夹紧到 -32768', clippedView.getInt16(46, true), -32768);

// 6. 空音频也要产出合法头
const empty = encodeWavFromFloat32(new Float32Array(0), 16000);
eq('空音频长度 44', empty.byteLength, 44);

// 7. 120s / 16k 单声道体积应在后端 25MB 限制内（约 3.8MB）
const frames120s = TRANSCODE_TARGET_SAMPLE_RATE * 120;
eq('120s PCM 字节数', frames120s * 2, 3840000);
check('120s WAV 小于 25MB', 44 + frames120s * 2 < 25 * 1024 * 1024);

if (failures.length > 0) {
  console.error(`audio_transcode: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('audio_transcode: all checks passed');
