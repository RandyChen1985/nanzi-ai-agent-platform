/**
 * 生成智能体头像的插画风静态资源（仅 82 个新图标，老 18 个永远不动）。
 *
 * 用法：
 *   node frontend/scripts/generate-agent-avatars.mjs          写入 82 张 SVG
 *   node frontend/scripts/generate-agent-avatars.mjs --check  只校验，不写文件
 *
 * 资源必须沿用 `frontend/public/agent-avatars/` 下的短路径：`<img>` 直接加载，
 * 每个文件 <4KB，避免被 Vite 内联成 data URI（智能体头像字段只有 255 字符上限）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { AGENT_AVATAR_ILLUSTRATIONS } from './agent-avatar-illustrations.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const LIBRARY_PATH = path.join(ROOT, 'frontend/src/utils/agentAvatarLibrary.ts');
const OUTPUT_DIR = path.join(ROOT, 'frontend/public/agent-avatars');

const LEGACY_IDS = new Set([
  'default',
  'robot',
  'spark',
  'cyber',
  'scholar',
  'service',
  'analytics',
  'shield',
  'code',
  'creative',
  'writer',
  'translate',
  'legal',
  'finance',
  'medical',
  'devops',
  'marketing',
  'assistant',
]);

const RECORD_PATTERN =
  /\{ id: "([^"]+)", name: "([^"]+)", group: "([a-z]+)"(?:, isDefault: true)? \}/g;

function readRecords() {
  const source = fs.readFileSync(LIBRARY_PATH, 'utf8');
  const records = [...source.matchAll(RECORD_PATTERN)].map((match) => ({
    id: match[1],
    name: match[2],
    group: match[3],
  }));
  if (records.length !== 100) {
    throw new Error(`期望解析 100 条预设记录，实际 ${records.length} 条`);
  }
  return records;
}

function buildIllustrations(records) {
  const illustrations = new Map();
  for (const item of AGENT_AVATAR_ILLUSTRATIONS) {
    if (!item || typeof item.id !== 'string') {
      throw new Error('插画定义缺少 id');
    }
    if (illustrations.has(item.id)) {
      throw new Error(`插画 id 重复：${item.id}`);
    }
    if (!Array.isArray(item.colors) || item.colors.length !== 3) {
      throw new Error(`插画 ${item.id} 需要 3 个背景渐变色`);
    }
    if (!item.colors.every((color) => /^#[0-9a-fA-F]{6}$/.test(color))) {
      throw new Error(`插画 ${item.id} 的背景色必须是 #rrggbb`);
    }
    if (typeof item.art !== 'string' || !item.art.trim()) {
      throw new Error(`插画 ${item.id} 缺少矢量内容`);
    }
    illustrations.set(item.id, item);
  }

  const newRecords = records.filter((record) => !LEGACY_IDS.has(record.id));
  if (newRecords.length !== 82) {
    throw new Error(`期望 82 个新图标，实际 ${newRecords.length} 个`);
  }
  const missing = newRecords.filter((record) => !illustrations.has(record.id)).map((record) => record.id);
  const unexpected = [...illustrations.keys()].filter(
    (id) => !newRecords.some((record) => record.id === id),
  );
  if (missing.length || unexpected.length) {
    throw new Error(
      `插画定义与预设清单不一致；缺少：${missing.join(', ') || '无'}；多出：${unexpected.join(', ') || '无'}`,
    );
  }
  return newRecords.map((record) => ({ record, illustration: illustrations.get(record.id) }));
}

function indentBlock(block, spaces) {
  const prefix = ' '.repeat(spaces);
  return block
    .trim()
    .split('\n')
    .map((line) => (line.trim() ? `${prefix}${line.trim()}` : ''))
    .join('\n');
}

function buildIllustratedSvg(record, illustration) {
  const { id } = record;
  const [dark, mid, light] = illustration.colors;
  const backgroundId = `bg-${id}`;
  const whiteId = `w-${id}`;
  const art = illustration.art.trim().split('{{W}}').join(`url(#${whiteId})`);

  const svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128" data-avatar-style="illustrated">',
    '  <!-- 由 frontend/scripts/generate-agent-avatars.mjs 生成，请勿手改 -->',
    '  <defs>',
    `    <linearGradient id="${backgroundId}" x1="0%" y1="0%" x2="100%" y2="100%">`,
    `      <stop offset="0%" stop-color="${dark}" />`,
    `      <stop offset="50%" stop-color="${mid}" />`,
    `      <stop offset="100%" stop-color="${light}" />`,
    '    </linearGradient>',
    `    <linearGradient id="${whiteId}" x1="0%" y1="0%" x2="0%" y2="100%">`,
    '      <stop offset="0%" stop-color="#ffffff" />',
    '      <stop offset="100%" stop-color="#e2e8f0" />',
    '    </linearGradient>',
    '  </defs>',
    `  <circle cx="64" cy="64" r="58" fill="url(#${backgroundId})" />`,
    indentBlock(art, 2),
    '</svg>',
    '',
  ].join('\n');

  const definedIdList = [...svg.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]);
  const definedIds = new Set(definedIdList);
  const referencedIds = [...svg.matchAll(/url\(#([^)]+)\)/g)].map((match) => match[1]);
  for (const reference of referencedIds) {
    if (!definedIds.has(reference)) {
      throw new Error(`插画 ${id} 引用了未定义的 id：${reference}`);
    }
  }
  if (definedIds.size !== definedIdList.length) {
    throw new Error(`插画 ${id} 存在重复 id`);
  }
  if (Buffer.byteLength(svg, 'utf8') >= 4096) {
    throw new Error(`插画 ${id} 超过 4KB，会被 Vite 内联成 data URI`);
  }
  return svg;
}

function main() {
  const args = process.argv.slice(2);
  const unknownArgs = args.filter((arg) => arg !== '--check');
  if (unknownArgs.length) {
    console.error(`未知参数：${unknownArgs.join(' ')}`);
    process.exit(1);
  }
  const checkOnly = args.includes('--check');
  const records = readRecords();
  const items = buildIllustrations(records);

  const mismatches = [];
  for (const { record, illustration } of items) {
    const filename = `nanzi-agent-avatar-${record.id}.svg`;
    const outputPath = path.join(OUTPUT_DIR, filename);
    const svg = buildIllustratedSvg(record, illustration);
    if (checkOnly) {
      const current = fs.existsSync(outputPath) ? fs.readFileSync(outputPath, 'utf8') : null;
      if (current !== svg) {
        mismatches.push(filename);
      }
    } else {
      fs.writeFileSync(outputPath, svg, 'utf8');
    }
  }

  if (checkOnly) {
    if (mismatches.length) {
      console.error(`有 ${mismatches.length} 张插画资源与源码定义不一致：${mismatches.slice(0, 8).join(', ')}`);
      process.exit(1);
    }
    console.log(`agent avatars: ${items.length} illustrated assets up to date`);
    return;
  }
  console.log(`agent avatars: wrote ${items.length} illustrated assets`);
}

main();
