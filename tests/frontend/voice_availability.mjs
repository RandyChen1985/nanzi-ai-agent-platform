/**
 * 行为测试：浏览器录音能力判定（`utils/voiceAvailability.ts`）。
 *
 * 背景（用户反馈）：用 `http://192.168.x.x` 访问平台，点麦克风报「当前浏览器环境
 * 无法访问麦克风（请确认使用 HTTPS 或 localhost 访问，并更新浏览器）」。根因是
 * 浏览器只在安全上下文里暴露 `navigator.mediaDevices`，原有实现把「环境不是 HTTPS」
 * 和「浏览器太旧」混成一句，用户不知道该改访问方式还是换浏览器。
 *
 * 这里用 ts_module_loader 加载真实模块（不复制逻辑），锁住四件事：
 * 1. https / localhost / 127.0.0.1 判为可用；
 * 2. HTTP + 内网 IP 判为 `insecure_context`，且优先级高于「API 缺失」
 *    （否则会被误报成浏览器不支持，把人引向错误方向）；
 * 3. 安全上下文下的 API 缺失 / MediaRecorder 缺失有各自原因；
 * 4. 文案必须给出「改用 localhost 或配 HTTPS」这类可执行下一步。
 */
import { createRequire } from 'node:module';

const { loadModule } = createRequire(import.meta.url)('./ts_module_loader.cjs');

const { detectVoiceUnavailableReason, describeVoiceUnavailable } = loadModule(
  'frontend/src/utils/voiceAvailability.ts',
);

const failures = [];
const check = (name, condition, detail = '') => {
  if (!condition) failures.push(detail ? `${name} —— ${detail}` : name);
};
const eq = (name, actual, expected) => {
  check(name, actual === expected, `实际 ${JSON.stringify(actual)}，应为 ${JSON.stringify(expected)}`);
};

/** 按用例伪造浏览器环境；navigator 在 Node 里是只读 getter，必须用 defineProperty。 */
function setEnv({ secure, hostname, mediaDevices = true, mediaRecorder = true }) {
  globalThis.window = {
    isSecureContext: secure,
    location: { hostname, origin: `http://${hostname}:8080` },
  };
  Object.defineProperty(globalThis, 'navigator', {
    value: mediaDevices ? { mediaDevices: { getUserMedia() {} } } : {},
    configurable: true,
    writable: true,
  });
  if (mediaRecorder) {
    globalThis.MediaRecorder = function MediaRecorder() {};
  } else {
    delete globalThis.MediaRecorder;
  }
}

// 1. 可用环境
setEnv({ secure: true, hostname: 'agent.example.com' });
eq('https 完整环境可用', detectVoiceUnavailableReason(), '');

setEnv({ secure: false, hostname: 'localhost' });
eq('http://localhost 视为安全上下文', detectVoiceUnavailableReason(), '');

setEnv({ secure: false, hostname: '127.0.0.1' });
eq('http://127.0.0.1 视为安全上下文', detectVoiceUnavailableReason(), '');

// 2. 用户现场：HTTP + 内网 IP
setEnv({ secure: false, hostname: '192.168.1.10' });
eq('http + 内网 IP 判为不安全上下文', detectVoiceUnavailableReason(), 'insecure_context');

const insecureHint = describeVoiceUnavailable('insecure_context');
check('不安全上下文文案带上当前地址', insecureHint.includes('http://192.168.1.10:8080'), insecureHint);
check('不安全上下文文案说明 HTTPS 或 localhost', insecureHint.includes('HTTPS 或 localhost'), insecureHint);
check('不安全上下文文案给出具体下一步', insecureHint.includes('http://localhost'), insecureHint);
check('不安全上下文文案不再让人去升级浏览器', !insecureHint.includes('升级浏览器'), insecureHint);

// 3. 安全上下文下 API 缺失的两个分支
setEnv({ secure: true, hostname: 'agent.example.com', mediaDevices: false });
eq('无 mediaDevices 判为浏览器不支持', detectVoiceUnavailableReason(), 'unsupported_browser');
check('浏览器不支持文案提到升级/换浏览器', describeVoiceUnavailable('unsupported_browser').includes('浏览器'));

setEnv({ secure: true, hostname: 'agent.example.com', mediaRecorder: false });
eq('无 MediaRecorder 单独归因', detectVoiceUnavailableReason(), 'no_media_recorder');
check('MediaRecorder 文案点名 MediaRecorder', describeVoiceUnavailable('no_media_recorder').includes('MediaRecorder'));

// 4. 判定优先级：HTTP 环境即使没有 mediaDevices，也要先说「环境不安全」
setEnv({ secure: false, hostname: '10.0.0.8', mediaDevices: false });
eq('HTTP 优先归因为不安全上下文', detectVoiceUnavailableReason(), 'insecure_context');

// 非 HTTPS 宿主页嵌入 http://localhost iframe：浏览器置 isSecureContext=false 且隐藏 mediaDevices
setEnv({ secure: false, hostname: 'localhost', mediaDevices: false });
eq('非安全宿主嵌入 localhost iframe 归因为不安全上下文', detectVoiceUnavailableReason(), 'insecure_context');

// 5. 空原因不产生误导性文案
eq('可用时文案为空', describeVoiceUnavailable(''), '');

// 6. 非浏览器环境（SSR / 预渲染）不能崩
delete globalThis.window;
delete globalThis.navigator;
eq('无 window 时按不支持处理', detectVoiceUnavailableReason(), 'unsupported_browser');

if (failures.length > 0) {
  console.error(`voice_availability: ${failures.length} 项失败`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log('voice_availability: all checks passed');
