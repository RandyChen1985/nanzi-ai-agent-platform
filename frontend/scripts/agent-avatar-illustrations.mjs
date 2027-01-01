/**
 * 智能体头像插画定义（82 个非老图标）。
 *
 * 由 2027-01-01 已确认的 24 个样张与按同一画法补齐的 58 个图标组成：
 * - colors 是背景三色渐变（深 → 中 → 亮）；
 * - art 中的 `{{W}}` 会替换为当前文件专属的白色纵向渐变 `url(#w-<id>)`；
 * - 主形用白色实心，细节用同色系深色、高光与少量金色/白色点缀；
 * - 每个 id 必须对应 `agentAvatarLibrary.ts` 中一个非老图标。
 *
 * 资源由 `frontend/scripts/generate-agent-avatars.mjs` 生成，
 * 不要直接手改 `frontend/public/agent-avatars/*.svg`。
 */
export const AGENT_AVATAR_ILLUSTRATIONS = [
  {
    id: 'crown',
    colors: ['#92400e', '#d97706', '#fbbf24'],
    art: `
      <path d="M30 88 L24 50 L43 64 L60 34 L77 64 L96 50 L90 88 Z" fill="{{W}}" stroke="#ffffff" stroke-width="4" stroke-linejoin="round"/>
      <rect x="30" y="90" width="60" height="12" rx="6" fill="{{W}}"/>
      <circle cx="24" cy="48" r="4.5" fill="#0e7490"/>
      <circle cx="60" cy="32" r="5.5" fill="#0e7490"/>
      <circle cx="96" cy="48" r="4.5" fill="#0e7490"/>
      <circle cx="58.5" cy="30.5" r="1.8" fill="#ffffff"/>
      <circle cx="40" cy="96" r="2" fill="#0e7490" opacity=".8"/>
      <circle cx="52" cy="96" r="2" fill="#0e7490" opacity=".6"/>
      <circle cx="64" cy="96" r="2" fill="#0e7490" opacity=".4"/>
      <path d="M99 28 l2 5.2 5.2 2 -5.2 2 -2 5.2 -2-5.2 -5.2-2 5.2-2z" fill="#ffffff" opacity=".9"/>
      <circle cx="106" cy="46" r="1.6" fill="#ffffff" opacity=".7"/>
    `,
  },
  {
    id: 'gem',
    colors: ['#1e3a8a', '#4338ca', '#818cf8'],
    art: `
      <path d="M64 27 L97 50 L64 101 L31 50 Z" fill="{{W}}" stroke="#ffffff" stroke-width="4" stroke-linejoin="round"/>
      <path d="M31 50 H97 M64 27 L48 50 L64 101 M64 27 L80 50" fill="none" stroke="#4338ca" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" opacity=".8"/>
      <path d="M100 24 l2.4 6.2 6.2 2.4 -6.2 2.4 -2.4 6.2 -2.4-6.2 -6.2-2.4 6.2-2.4z" fill="#fde68a"/>
      <circle cx="46" cy="43" r="2.4" fill="#ffffff" opacity=".9"/>
    `,
  },
  {
    id: 'medal',
    colors: ['#9a3412', '#ea580c', '#fb923c'],
    art: `
      <path d="M46 70 L36 104 L49 100 L58 108 L62 78 Z" fill="{{W}}" opacity=".92"/>
      <path d="M82 70 L92 104 L79 100 L70 108 L66 78 Z" fill="{{W}}" opacity=".92"/>
      <circle cx="64" cy="56" r="27" fill="{{W}}"/>
      <circle cx="64" cy="56" r="20" fill="none" stroke="#f59e0b" stroke-width="3.2" opacity=".85"/>
      <path d="M64 42 l4.8 9.7 10.7 1.6 -7.7 7.5 1.8 10.7 -9.6-5 -9.6 5 1.8-10.7 -7.7-7.5 10.7-1.6z" fill="#0e7490"/>
      <circle cx="52" cy="46" r="2.2" fill="#ffffff" opacity=".9"/>
      <circle cx="95" cy="31" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'chat',
    colors: ['#0e7490', '#0891b2', '#22d3ee'],
    art: `
      <path d="M30 34 H98 a14 14 0 0 1 14 14 V74 a14 14 0 0 1-14 14 H52 L34 102 V88 H30 a14 14 0 0 1-14-14 V48 a14 14 0 0 1 14-14 Z" fill="{{W}}"/>
      <circle cx="47" cy="62" r="6" fill="#0e7490"/>
      <circle cx="64" cy="62" r="6" fill="#0e7490" opacity=".82"/>
      <circle cx="81" cy="62" r="6" fill="#0e7490" opacity=".64"/>
      <path d="M100 24 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
      <circle cx="34" cy="44" r="2.2" fill="#ffffff" opacity=".9"/>
    `,
  },
  {
    id: 'brain',
    colors: ['#5b21b6', '#7c3aed', '#a855f7'],
    art: `
      <path d="M60 37 C50 29 36 34 35 47 C24 51 22 67 32 75 C33 88 47 94 60 88 Z" fill="{{W}}"/>
      <path d="M68 37 C78 29 92 34 93 47 C104 51 106 67 96 75 C95 88 81 94 68 88 Z" fill="{{W}}"/>
      <path d="M45 54 c4-4 7 3 11-1 M42 66 c4-3 7 3 12 0 M52 78 c4-3 8 2 11-1 M83 54 c-4-4-7 3-11-1 M86 66 c-4-3-7 3-12 0 M76 78 c-4-3-8 2-11-1" fill="none" stroke="#6d28d9" stroke-width="3" stroke-linecap="round" opacity=".8"/>
      <circle cx="45" cy="53" r="3" fill="#fbbf24"/>
      <circle cx="52" cy="77" r="3" fill="#fbbf24"/>
      <circle cx="83" cy="53" r="3" fill="#fbbf24"/>
      <circle cx="76" cy="77" r="3" fill="#fbbf24"/>
      <path d="M99 25 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'lock',
    colors: ['#0f172a', '#1e3a8a', '#3b82f6'],
    art: `
      <path d="M42 56 V45 a22 22 0 0 1 44 0 V56" fill="none" stroke="#ffffff" stroke-width="10" stroke-linecap="round"/>
      <rect x="32" y="52" width="64" height="48" rx="14" fill="{{W}}"/>
      <circle cx="64" cy="72" r="7" fill="#334155"/>
      <rect x="60.5" y="76" width="7" height="14" rx="3.5" fill="#334155"/>
      <circle cx="64" cy="72" r="2" fill="#22d3ee"/>
      <circle cx="46" cy="64" r="2.6" fill="#ffffff" opacity=".9"/>
      <path d="M102 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#67e8f9"/>
    `,
  },
  {
    id: 'terminal',
    colors: ['#1e3a8a', '#0369a1', '#0ea5e9'],
    art: `
      <rect x="24" y="32" width="80" height="64" rx="14" fill="{{W}}"/>
      <circle cx="38" cy="43" r="3" fill="#f87171"/>
      <circle cx="48" cy="43" r="3" fill="#fbbf24"/>
      <circle cx="58" cy="43" r="3" fill="#34d399"/>
      <path d="M24 52 H104" fill="none" stroke="#dbeafe" stroke-width="2" opacity=".9"/>
      <path d="M40 60 l10 8 -10 8" fill="none" stroke="#0369a1" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M57 78 h14" stroke="#0369a1" stroke-width="7" stroke-linecap="round"/>
      <path d="M99 22 l2 5.4 5.4 2 -5.4 2 -2 5.4 -2-5.4 -5.4-2 5.4-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'database',
    colors: ['#1e40af', '#2563eb', '#60a5fa'],
    art: `
      <path d="M34 44 C34 34 94 34 94 44 V86 C94 98 34 98 34 86 Z" fill="{{W}}"/>
      <ellipse cx="64" cy="40" rx="30" ry="8" fill="#ffffff" opacity=".55"/>
      <path d="M34 58 C46 64 82 64 94 58" fill="none" stroke="#1d4ed8" stroke-width="3.4" opacity=".65"/>
      <path d="M34 72 C46 78 82 78 94 72" fill="none" stroke="#1d4ed8" stroke-width="3.4" opacity=".65"/>
      <circle cx="95" cy="34" r="2.8" fill="#fde68a"/>
      <path d="M102 46 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#ffffff" opacity=".8"/>
    `,
  },
  {
    id: 'report',
    colors: ['#1e40af', '#2563eb', '#3b82f6'],
    art: `
      <path d="M32 24 H72 L94 46 V102 H32 Z" fill="{{W}}"/>
      <path d="M72 24 L94 46 H79 a7 7 0 0 1-7-7 Z" fill="#dbeafe"/>
      <rect x="42" y="36" width="22" height="4" rx="2" fill="#93c5fd"/>
      <rect x="42" y="45" width="14" height="4" rx="2" fill="#93c5fd" opacity=".8"/>
      <rect x="42" y="68" width="9" height="22" rx="4" fill="#2563eb"/>
      <rect x="56" y="59" width="9" height="31" rx="4" fill="#2563eb"/>
      <rect x="70" y="50" width="9" height="40" rx="4" fill="#f59e0b"/>
      <rect x="42" y="91" width="37" height="4" rx="2" fill="#93c5fd"/>
      <path d="M102 25 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'chart',
    colors: ['#0f766e', '#0d9488', '#2dd4bf'],
    art: `
      <rect x="32" y="60" width="14" height="36" rx="5" fill="{{W}}"/>
      <rect x="52" y="46" width="14" height="50" rx="5" fill="{{W}}"/>
      <rect x="72" y="30" width="14" height="66" rx="5" fill="{{W}}"/>
      <rect x="28" y="96" width="72" height="5" rx="2.5" fill="#ffffff" opacity=".85"/>
      <circle cx="100" cy="30" r="3" fill="#fde68a"/>
      <path d="M103 48 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="#ffffff" opacity=".8"/>
    `,
  },
  {
    id: 'pie',
    colors: ['#a21caf', '#c026d3', '#f0abfc'],
    art: `
      <circle cx="62" cy="66" r="34" fill="{{W}}"/>
      <path d="M66 62 L66 28 A34 34 0 0 1 100 62 Z" fill="#fde68a"/>
      <path d="M66 62 L66 28 M66 62 H100" fill="none" stroke="#a21caf" stroke-width="4" stroke-linecap="round"/>
      <circle cx="52" cy="52" r="3" fill="#ffffff" opacity=".9"/>
      <path d="M102 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#ffffff" opacity=".85"/>
    `,
  },
  {
    id: 'abtest',
    colors: ['#6b21a8', '#9333ea', '#c084fc'],
    art: `
      <defs><clipPath id="clip-abtest"><path d="M55 52 L35 86 a11 11 0 0 0 9.6 16 h38.8 A11 11 0 0 0 93 86 L73 52 Z"/></clipPath></defs>
      <rect x="48" y="20" width="32" height="11" rx="5.5" fill="{{W}}"/>
      <rect x="54" y="29" width="20" height="26" rx="5" fill="{{W}}"/>
      <path d="M55 52 L35 86 a11 11 0 0 0 9.6 16 h38.8 A11 11 0 0 0 93 86 L73 52 Z" fill="{{W}}"/>
      <g clip-path="url(#clip-abtest)"><rect x="24" y="77" width="80" height="34" fill="#22d3ee"/></g>
      <circle cx="56" cy="90" r="3" fill="#ffffff"/>
      <circle cx="68" cy="84" r="2.4" fill="#ffffff" opacity=".85"/>
      <circle cx="74" cy="95" r="2" fill="#ffffff" opacity=".75"/>
      <path d="M100 24 l2 5.4 5.4 2 -5.4 2 -2 5.4 -2-5.4 -5.4-2 5.4-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'stamp',
    colors: ['#9f1239', '#e11d48', '#fb7185'],
    art: `
      <rect x="52" y="22" width="24" height="24" rx="9" fill="{{W}}"/>
      <path d="M44 76 C44 62 48 46 52 46 H76 C80 46 84 62 84 76 Z" fill="{{W}}"/>
      <rect x="32" y="74" width="64" height="20" rx="7" fill="{{W}}"/>
      <rect x="32" y="88" width="64" height="6" rx="3" fill="#9f1239" opacity=".7"/>
      <path d="M64 77 l2.6 5.4 5.9.9 -4.3 4.2 1 5.9 -5.2-2.8 -5.2 2.8 1-5.9 -4.3-4.2 5.9-.9z" fill="#f59e0b"/>
      <rect x="40" y="104" width="48" height="3.5" rx="1.7" fill="#ffffff" opacity=".65"/>
      <path d="M99 30 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'kanban',
    colors: ['#3730a3', '#4338ca', '#a5b4fc'],
    art: `
      <rect x="28" y="28" width="20" height="70" rx="8" fill="{{W}}"/>
      <rect x="54" y="28" width="20" height="54" rx="8" fill="{{W}}"/>
      <rect x="80" y="28" width="20" height="40" rx="8" fill="{{W}}"/>
      <rect x="34" y="38" width="8" height="8" rx="2.4" fill="#fbbf24"/>
      <rect x="34" y="52" width="8" height="8" rx="2.4" fill="#f87171"/>
      <rect x="34" y="66" width="8" height="8" rx="2.4" fill="#34d399"/>
      <rect x="60" y="38" width="8" height="8" rx="2.4" fill="#22d3ee"/>
      <rect x="60" y="52" width="8" height="8" rx="2.4" fill="#c084fc"/>
      <rect x="86" y="38" width="8" height="8" rx="2.4" fill="#fb7185"/>
      <circle cx="103" cy="26" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'contract',
    colors: ['#5b21b6', '#6d28d9', '#c4b5fd'],
    art: `
      <path d="M32 24 H72 L92 44 V102 H32 Z" fill="{{W}}"/>
      <path d="M72 24 L92 44 H78 a6 6 0 0 1-6-6 Z" fill="#ddd6fe"/>
      <rect x="42" y="40" width="22" height="4" rx="2" fill="#c4b5fd"/>
      <rect x="42" y="50" width="28" height="4" rx="2" fill="#c4b5fd"/>
      <rect x="42" y="60" width="18" height="4" rx="2" fill="#c4b5fd"/>
      <path d="M44 88 c3-8 7 4 10-1 s5-5 9 0 s6-5 10-2" fill="none" stroke="#f59e0b" stroke-width="4" stroke-linecap="round"/>
      <path d="M84 66 L99 81 L92 88 L77 73 Z" fill="#fbbf24"/>
      <path d="M77 73 L84 80 L81 92 a2 2 0 0 1-3 1 L70 86 a2 2 0 0 1 .5-3 Z" fill="#ffffff" stroke="#4c1d95" stroke-width="2" stroke-linejoin="round"/>
      <path d="M90 72 L96 78" stroke="#ffffff" stroke-width="3" stroke-linecap="round"/>
      <circle cx="100" cy="30" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'receipt',
    colors: ['#065f46', '#059669', '#34d399'],
    art: `
      <path d="M38 22 H90 V100 L84 94 L78 100 L72 94 L66 100 L60 94 L54 100 L48 94 L42 100 L38 96 Z" fill="{{W}}"/>
      <rect x="46" y="34" width="36" height="4" rx="2" fill="#34d399"/>
      <rect x="46" y="44" width="26" height="4" rx="2" fill="#34d399" opacity=".8"/>
      <rect x="46" y="54" width="32" height="4" rx="2" fill="#34d399" opacity=".65"/>
      <circle cx="80" cy="78" r="11" fill="#fbbf24"/>
      <circle cx="80" cy="78" r="8.2" fill="none" stroke="#ffffff" stroke-width="2" opacity=".85"/>
      <path d="M76 74 l4 4.5 4-4.5 M80 78.5 v6 M76.5 81 h7 M76.5 84 h7" fill="none" stroke="#ffffff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="102" cy="28" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'bulb',
    colors: ['#92400e', '#d97706', '#fbbf24'],
    art: `
      <circle cx="64" cy="54" r="30" fill="{{W}}"/>
      <path d="M53 74 C56 82 57 86 57 90 H71 C71 86 72 82 75 74 Z" fill="{{W}}"/>
      <rect x="50" y="88" width="28" height="9" rx="4.5" fill="{{W}}"/>
      <rect x="54" y="97" width="20" height="6" rx="3" fill="{{W}}"/>
      <path d="M57 58 c2-6 5-6 7 0 c2-6 5-6 7 0" fill="none" stroke="#b45309" stroke-width="4" stroke-linecap="round"/>
      <path d="M103 30 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="#ffffff" opacity=".85"/>
      <circle cx="94" cy="42" r="2" fill="#ffffff" opacity=".7"/>
      <circle cx="38" cy="36" r="2" fill="#ffffff" opacity=".55"/>
    `,
  },
  {
    id: 'image',
    colors: ['#1d4ed8', '#2563eb', '#60a5fa'],
    art: `
      <defs><clipPath id="clip-image"><rect x="32" y="36" width="64" height="56" rx="11"/></clipPath></defs>
      <rect x="24" y="28" width="80" height="72" rx="16" fill="{{W}}"/>
      <g clip-path="url(#clip-image)">
        <rect x="32" y="36" width="64" height="56" fill="#1e3a8a"/>
        <circle cx="82" cy="50" r="6.5" fill="#fbbf24"/>
        <path d="M28 92 L50 60 L63 75 L76 56 L100 88 V94 H28 Z" fill="#ffffff"/>
      </g>
      <path d="M102 24 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="#fde68a"/>
    `,
  },
  {
    id: 'magic',
    colors: ['#6d28d9', '#8b5cf6', '#c084fc'],
    art: `
      <path d="M36 96 L84 46" fill="none" stroke="#ffffff" stroke-width="10" stroke-linecap="round"/>
      <circle cx="84" cy="46" r="6" fill="#fde68a"/>
      <path d="M92 16 l4 10 10 4 -10 4 -4 10 -4-10 -10-4 10-4z" fill="#ffffff"/>
      <path d="M104 46 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
      <circle cx="72" cy="26" r="2.6" fill="#ffffff" opacity=".85"/>
      <circle cx="52" cy="36" r="2" fill="#ffffff" opacity=".55"/>
    `,
  },
  {
    id: 'video',
    colors: ['#9f1239', '#be123c', '#fda4af'],
    art: `
      <rect x="24" y="42" width="48" height="44" rx="11" fill="{{W}}"/>
      <path d="M72 54 L100 40 V88 L72 74 Z" fill="{{W}}"/>
      <rect x="32" y="52" width="30" height="24" rx="6" fill="#9f1239"/>
      <path d="M42 58 L54 64 L42 70 Z" fill="#ffffff"/>
      <circle cx="92" cy="30" r="2.8" fill="#fde68a"/>
      <circle cx="104" cy="48" r="1.6" fill="#ffffff" opacity=".8"/>
    `,
  },
  {
    id: 'coffee',
    colors: ['#78350f', '#b45309', '#f59e0b'],
    art: `
      <path d="M28 50 H82 V70 C82 85 72 96 58 96 H52 C38 96 28 85 28 70 Z" fill="{{W}}"/>
      <path d="M82 58 h6 a12 12 0 0 1 0 24 h-6" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <ellipse cx="55" cy="50" rx="27" ry="8" fill="#92400e"/>
      <path d="M44 36 c-3-5 4-7 0-13 M62 36 c-3-5 4-7 0-13" fill="none" stroke="#ffffff" stroke-width="4" stroke-linecap="round" opacity=".85"/>
      <rect x="24" y="98" width="70" height="6" rx="3" fill="#ffffff" opacity=".85"/>
      <path d="M102 30 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'pet',
    colors: ['#831843', '#be185d', '#f472b6'],
    art: `
      <ellipse cx="40" cy="48" rx="9" ry="12" transform="rotate(-18 40 48)" fill="{{W}}"/>
      <ellipse cx="58" cy="36" rx="9" ry="12" fill="{{W}}"/>
      <ellipse cx="80" cy="36" rx="9" ry="12" fill="{{W}}"/>
      <ellipse cx="96" cy="48" rx="9" ry="12" transform="rotate(18 96 48)" fill="{{W}}"/>
      <path d="M64 58 c16 0 30 14 30 28 0 12-10 16-30 16s-30-4-30-16c0-14 14-28 30-28z" fill="{{W}}"/>
      <path d="M64 88 c-9-6-13-10-13-15 a6 6 0 0 1 13-3 a6 6 0 0 1 13 3 c0 5-4 9-13 15z" fill="#db2777" opacity=".85"/>
      <path d="M102 26 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'food',
    colors: ['#991b1b', '#dc2626', '#f87171'],
    art: `
      <path d="M70 26 L94 84 M82 22 L104 78" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round"/>
      <path d="M46 44 c-3-5 3-7 0-12 M60 44 c-3-5 3-7 0-12 M74 44 c-3-5 3-7 0-12" fill="none" stroke="#ffffff" stroke-width="4" stroke-linecap="round" opacity=".85"/>
      <path d="M34 54 H94 V78 C94 92 80 104 64 104 C48 104 34 92 34 78 Z" fill="{{W}}"/>
      <path d="M38 56 H90" fill="none" stroke="#b91c1c" stroke-width="3.4" stroke-linecap="round" opacity=".5"/>
      <circle cx="102" cy="32" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'game',
    colors: ['#5b21b6', '#7c3aed', '#a855f7'],
    art: `
      <path d="M44 42 H84 A22 22 0 0 1 104 62 L100 86 A12 12 0 0 1 81 95 L72 84 H56 L47 95 A12 12 0 0 1 28 86 L24 62 A22 22 0 0 1 44 42 Z" fill="{{W}}"/>
      <rect x="36" y="58" width="18" height="6" rx="3" fill="#6d28d9"/>
      <rect x="42" y="52" width="6" height="18" rx="3" fill="#6d28d9"/>
      <circle cx="82" cy="60" r="5" fill="#fbbf24"/>
      <circle cx="93" cy="68" r="5" fill="#f472b6"/>
      <circle cx="77" cy="72" r="5" fill="#22d3ee"/>
      <circle cx="88" cy="55" r="4" fill="#f87171"/>
      <path d="M102 26 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },

  // ── 通用与官方 ──────────────────────────────────────────────
  {
    id: 'bolt',
    colors: ['#b45309', '#f59e0b', '#fde047'],
    art: `
      <path d="M76 16 L36 72 H58 L52 112 L94 50 H72 Z" fill="{{W}}"/>
      <path d="M30 42 L20 58 M102 56 L112 72" fill="none" stroke="#7c2d12" stroke-width="5" stroke-linecap="round" opacity=".45"/>
      <path d="M98 25 l2 5.2 5.2 2 -5.2 2 -2 5.2 -2-5.2 -5.2-2 5.2-2z" fill="{{W}}" opacity=".9"/>
      <circle cx="99" cy="52" r="2.8" fill="#fde68a"/>
      <path d="M42 82 H58" stroke="#7c2d12" stroke-width="4" stroke-linecap="round" opacity=".35"/>
    `,
  },
  {
    id: 'cloud',
    colors: ['#075985', '#0284c7', '#7dd3fc'],
    art: `
      <path d="M34 96 C19 96 13 80 23 69 C21 55 34 45 48 49 C55 31 82 28 90 48 C103 45 114 56 110 70 C114 85 101 98 88 96 Z" fill="{{W}}"/>
      <path d="M45 69 H83 M50 82 H78" stroke="#0369a1" stroke-width="4" stroke-linecap="round" opacity=".55"/>
      <circle cx="45" cy="69" r="5" fill="#0369a1"/>
      <circle cx="64" cy="69" r="5" fill="#0369a1" opacity=".85"/>
      <circle cx="83" cy="69" r="5" fill="#0369a1" opacity=".7"/>
      <circle cx="64" cy="82" r="4" fill="#fbbf24"/>
      <path d="M102 25 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="{{W}}" opacity=".9"/>
    `,
  },
  {
    id: 'compass',
    colors: ['#9f1239', '#e11d48', '#fb7185'],
    art: `
      <circle cx="64" cy="65" r="40" fill="{{W}}"/>
      <circle cx="64" cy="65" r="30" fill="#be123c" opacity=".92"/>
      <path d="M86 42 L72 70 L42 88 L56 60 Z" fill="{{W}}"/>
      <path d="M86 42 L72 70 L56 60 Z" fill="#fde68a"/>
      <circle cx="64" cy="65" r="5" fill="{{W}}"/>
      <path d="M44 24 l4 4 -4 4 M84 24 l-4 4 4 4" fill="none" stroke="#ffffff" stroke-width="4" stroke-linecap="round"/>
      <circle cx="104" cy="32" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'heart',
    colors: ['#9f1239', '#db2777', '#f9a8d4'],
    art: `
      <path d="M64 102 C34 80 22 62 28 48 C34 33 54 28 64 44 C74 28 94 33 100 48 C106 62 94 80 64 102 Z" fill="{{W}}"/>
      <path d="M40 60 H52 L58 48 L66 76 L72 60 H88" fill="none" stroke="#be185d" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M99 23 l2 5.2 5.2 2 -5.2 2 -2 5.2 -2-5.2 -5.2-2 5.2-2z" fill="{{W}}" opacity=".9"/>
      <circle cx="92" cy="47" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'leaf',
    colors: ['#166534', '#16a34a', '#86efac'],
    art: `
      <path d="M28 96 C28 54 56 26 102 24 C102 64 82 94 44 98 Z" fill="{{W}}"/>
      <path d="M40 94 C54 72 70 52 92 34" fill="none" stroke="#166534" stroke-width="5" stroke-linecap="round" opacity=".8"/>
      <path d="M54 76 C52 66 56 56 64 50 M67 62 C66 52 70 44 78 38" fill="none" stroke="#166534" stroke-width="3.6" stroke-linecap="round" opacity=".65"/>
      <circle cx="50" cy="48" r="4" fill="{{W}}" opacity=".9"/>
      <circle cx="102" cy="30" r="2.8" fill="#fde68a"/>
      <path d="M30 106 C40 102 48 102 58 106" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round" opacity=".6"/>
    `,
  },
  {
    id: 'cube',
    colors: ['#1e3a8a', '#2563eb', '#60a5fa'],
    art: `
      <path d="M64 20 L100 40 L64 60 L28 40 Z" fill="{{W}}"/>
      <path d="M28 40 L64 60 V104 L28 84 Z" fill="{{W}}" opacity=".95"/>
      <path d="M100 40 L64 60 V104 L100 84 Z" fill="{{W}}" opacity=".82"/>
      <path d="M28 40 L64 60 L100 40 M64 60 V104" fill="none" stroke="#1e3a8a" stroke-width="3" stroke-linejoin="round" opacity=".55"/>
      <circle cx="98" cy="26" r="3" fill="#fde68a"/>
      <path d="M43 54 L57 62" stroke="#1e3a8a" stroke-width="4" stroke-linecap="round" opacity=".35"/>
    `,
  },

  // ── 技术研发 ────────────────────────────────────────────────
  {
    id: 'server',
    colors: ['#334155', '#475569', '#94a3b8'],
    art: `
      <rect x="24" y="28" width="80" height="32" rx="12" fill="{{W}}"/>
      <rect x="24" y="68" width="80" height="32" rx="12" fill="{{W}}"/>
      <circle cx="38" cy="44" r="4.5" fill="#34d399"/>
      <circle cx="52" cy="44" r="4.5" fill="#fbbf24"/>
      <circle cx="38" cy="84" r="4.5" fill="#34d399"/>
      <circle cx="52" cy="84" r="4.5" fill="#f87171"/>
      <path d="M70 44 H92 M70 84 H92" stroke="#334155" stroke-width="5" stroke-linecap="round" opacity=".55"/>
      <path d="M104 24 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'chip',
    colors: ['#6d28d9', '#7c3aed', '#a78bfa'],
    art: `
      <rect x="40" y="40" width="48" height="48" rx="13" fill="{{W}}"/>
      <rect x="52" y="52" width="24" height="24" rx="7" fill="#5b21b6"/>
      <circle cx="64" cy="64" r="6" fill="#fde68a"/>
      <path d="M50 22 V40 M64 20 V40 M78 22 V40 M50 88 V106 M64 88 V108 M78 88 V106" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round"/>
      <rect x="22" y="50" width="18" height="9" rx="4.5" fill="{{W}}"/>
      <rect x="22" y="69" width="18" height="9" rx="4.5" fill="{{W}}"/>
      <rect x="88" y="50" width="18" height="9" rx="4.5" fill="{{W}}"/>
      <rect x="88" y="69" width="18" height="9" rx="4.5" fill="{{W}}"/>
      <circle cx="102" cy="30" r="2.8" fill="#fde68a"/>
    `,
  },
  {
    id: 'branch',
    colors: ['#075985', '#0369a1', '#38bdf8'],
    art: `
      <path d="M44 30 V98 M44 58 C44 76 84 64 84 88" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <circle cx="44" cy="28" r="11" fill="{{W}}"/>
      <circle cx="44" cy="98" r="11" fill="{{W}}"/>
      <circle cx="44" cy="58" r="10" fill="{{W}}"/>
      <circle cx="84" cy="90" r="11" fill="{{W}}"/>
      <circle cx="44" cy="28" r="4.5" fill="#0369a1"/>
      <circle cx="44" cy="58" r="4" fill="#fbbf24"/>
      <circle cx="84" cy="90" r="4.5" fill="#0369a1"/>
      <path d="M102 26 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'rocket',
    colors: ['#9a3412', '#c2410c', '#fb923c'],
    art: `
      <path d="M64 14 C84 32 88 54 86 78 H42 C40 54 44 32 64 14 Z" fill="{{W}}"/>
      <path d="M42 60 L24 84 L44 78 Z" fill="{{W}}" opacity=".92"/>
      <path d="M86 60 L104 84 L84 78 Z" fill="{{W}}" opacity=".92"/>
      <path d="M52 84 C52 96 57 106 64 114 C71 106 76 96 76 84 Z" fill="#fde047"/>
      <path d="M58 84 C58 94 61 101 64 106 C67 101 70 94 70 84 Z" fill="#ffffff" opacity=".75"/>
      <circle cx="64" cy="46" r="12" fill="#7c2d12"/>
      <circle cx="64" cy="46" r="8" fill="#fde68a"/>
      <circle cx="60" cy="42" r="2.4" fill="#ffffff"/>
      <circle cx="99" cy="28" r="3" fill="{{W}}"/>
      <circle cx="28" cy="36" r="2.2" fill="#fde68a"/>
    `,
  },
  {
    id: 'bug',
    colors: ['#7f1d1d', '#b91c1c', '#f87171'],
    art: `
      <ellipse cx="64" cy="68" rx="26" ry="32" fill="{{W}}"/>
      <circle cx="64" cy="36" r="16" fill="{{W}}"/>
      <path d="M38 54 L24 46 M36 68 L20 68 M40 82 L26 94 M90 54 L104 46 M92 68 L108 68 M88 82 L102 94" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round"/>
      <path d="M52 28 C46 22 44 18 42 14 M76 28 C82 22 84 18 86 14" fill="none" stroke="#ffffff" stroke-width="6" stroke-linecap="round"/>
      <circle cx="57" cy="36" r="4" fill="#7f1d1d"/>
      <circle cx="71" cy="36" r="4" fill="#7f1d1d"/>
      <circle cx="57" cy="35" r="1.4" fill="#ffffff"/>
      <circle cx="71" cy="35" r="1.4" fill="#ffffff"/>
      <path d="M64 46 V96" stroke="#7f1d1d" stroke-width="3" opacity=".6"/>
      <path d="M44 62 H84 M44 76 H84" stroke="#7f1d1d" stroke-width="3" opacity=".45"/>
      <circle cx="64" cy="60" r="5" fill="#fbbf24"/>
    `,
  },
  {
    id: 'plug',
    colors: ['#115e59', '#0f766e', '#2dd4bf'],
    art: `
      <rect x="12" y="52" width="40" height="32" rx="11" fill="{{W}}"/>
      <path d="M52 60 H72 M52 76 H72" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <rect x="78" y="42" width="34" height="52" rx="12" fill="{{W}}"/>
      <circle cx="88" cy="59" r="4.5" fill="#115e59"/>
      <circle cx="88" cy="77" r="4.5" fill="#115e59"/>
      <path d="M8 68 H16" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <path d="M72 56 l3 7 7 3 -7 3 -3 7 -3-7 -7-3 7-3z" fill="#fde68a"/>
      <circle cx="102" cy="30" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'flow',
    colors: ['#3730a3', '#4f46e5', '#a5b4fc'],
    art: `
      <rect x="42" y="20" width="44" height="28" rx="11" fill="{{W}}"/>
      <rect x="18" y="78" width="44" height="28" rx="11" fill="{{W}}"/>
      <rect x="66" y="78" width="44" height="28" rx="11" fill="{{W}}"/>
      <path d="M64 48 V62 M64 62 H40 V78 M64 62 H88 V78" fill="none" stroke="#ffffff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M57 34 l7 6 -7 6 Z" fill="#4f46e5"/>
      <path d="M30 92 l5 5 9-10" fill="none" stroke="#4f46e5" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="78" cy="92" r="4" fill="#fbbf24"/>
      <circle cx="88" cy="92" r="4" fill="#4f46e5"/>
      <path d="M101 25 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'laptop',
    colors: ['#1e3a8a', '#1d4ed8', '#60a5fa'],
    art: `
      <rect x="22" y="28" width="84" height="56" rx="11" fill="{{W}}"/>
      <rect x="31" y="37" width="66" height="38" rx="6" fill="#1e3a8a"/>
      <path d="M46 47 L36 56 L46 65 M82 47 L92 56 L82 65" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M56 77 H72" stroke="#fde68a" stroke-width="4" stroke-linecap="round"/>
      <path d="M18 88 H110 L98 102 H30 Z" fill="{{W}}"/>
      <path d="M52 94 H76" stroke="#1e3a8a" stroke-width="4" stroke-linecap="round" opacity=".45"/>
      <circle cx="100" cy="24" r="2.8" fill="#fde68a"/>
    `,
  },
  {
    id: 'wifi',
    colors: ['#075985', '#0284c7', '#7dd3fc'],
    art: `
      <path d="M24 48 C44 24 84 24 104 48" fill="none" stroke="#ffffff" stroke-width="11" stroke-linecap="round"/>
      <path d="M38 64 C50 48 78 48 90 64" fill="none" stroke="#ffffff" stroke-width="10" stroke-linecap="round"/>
      <path d="M51 79 C58 70 70 70 77 79" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <circle cx="64" cy="91" r="7.5" fill="{{W}}"/>
      <rect x="44" y="100" width="40" height="8" rx="4" fill="{{W}}"/>
      <circle cx="98" cy="30" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'sliders',
    colors: ['#334155', '#475569', '#94a3b8'],
    art: `
      <rect x="22" y="34" width="84" height="10" rx="5" fill="{{W}}"/>
      <rect x="22" y="60" width="84" height="10" rx="5" fill="{{W}}"/>
      <rect x="22" y="86" width="84" height="10" rx="5" fill="{{W}}"/>
      <circle cx="44" cy="39" r="12" fill="{{W}}"/>
      <circle cx="80" cy="65" r="12" fill="{{W}}"/>
      <circle cx="58" cy="91" r="12" fill="{{W}}"/>
      <circle cx="44" cy="39" r="5" fill="#fbbf24"/>
      <circle cx="80" cy="65" r="5" fill="#f472b6"/>
      <circle cx="58" cy="91" r="5" fill="#22d3ee"/>
    `,
  },
  {
    id: 'upload',
    colors: ['#075985', '#0284c7', '#7dd3fc'],
    art: `
      <path d="M34 88 C19 88 14 73 24 63 C22 50 34 41 47 45 C54 28 80 26 89 46 C102 43 113 53 110 67 C114 81 102 90 89 88 Z" fill="{{W}}"/>
      <path d="M64 80 V56 M52 66 L64 54 L76 66" fill="none" stroke="#0369a1" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M34 104 C47 98 81 98 94 104" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round" opacity=".55"/>
      <path d="M100 24 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="{{W}}" opacity=".9"/>
      <circle cx="100" cy="52" r="2.6" fill="#fde68a"/>
    `,
  },

  // ── 数据洞察 ────────────────────────────────────────────────
  {
    id: 'line',
    colors: ['#5b21b6', '#7c3aed', '#c084fc'],
    art: `
      <path d="M24 24 V98 H104" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M34 82 L52 64 L66 74 L92 40 V98 H34 Z" fill="{{W}}" opacity=".22"/>
      <path d="M34 82 L52 64 L66 74 L92 40" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="34" cy="82" r="8" fill="{{W}}"/>
      <circle cx="52" cy="64" r="8" fill="{{W}}"/>
      <circle cx="66" cy="74" r="8" fill="{{W}}"/>
      <circle cx="92" cy="40" r="9" fill="{{W}}"/>
      <circle cx="52" cy="64" r="3" fill="#fbbf24"/>
      <circle cx="92" cy="40" r="3.5" fill="#fbbf24"/>
      <circle cx="34" cy="82" r="3" fill="#6d28d9"/>
      <circle cx="66" cy="74" r="3" fill="#6d28d9"/>
      <path d="M104 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'funnel',
    colors: ['#0e7490', '#0891b2', '#67e8f9'],
    art: `
      <path d="M24 26 H104 L90 52 H38 Z" fill="{{W}}"/>
      <path d="M44 60 H84 L76 82 H52 Z" fill="{{W}}"/>
      <path d="M57 88 H71 L67 104 H61 Z" fill="{{W}}"/>
      <path d="M30 110 H98" fill="none" stroke="#ffffff" stroke-width="4" stroke-linecap="round" opacity=".55"/>
      <circle cx="64" cy="70" r="4" fill="#0e7490" opacity=".7"/>
      <circle cx="64" cy="96" r="3" fill="#fbbf24"/>
      <path d="M101 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'radar',
    colors: ['#14532d', '#15803d', '#86efac'],
    art: `
      <circle cx="64" cy="64" r="40" fill="{{W}}"/>
      <circle cx="64" cy="64" r="32" fill="#14532d" opacity=".92"/>
      <circle cx="64" cy="64" r="22" fill="none" stroke="#86efac" stroke-width="3" opacity=".8"/>
      <circle cx="64" cy="64" r="12" fill="none" stroke="#86efac" stroke-width="3" opacity=".7"/>
      <path d="M64 64 H96 M64 64 V32" stroke="#86efac" stroke-width="2.5" opacity=".55"/>
      <path d="M64 64 L96 64 A32 32 0 0 0 79 35 Z" fill="#4ade80" opacity=".45"/>
      <circle cx="82" cy="50" r="4.5" fill="{{W}}"/>
      <circle cx="54" cy="82" r="3.5" fill="{{W}}"/>
      <circle cx="64" cy="64" r="3" fill="#fde68a"/>
      <path d="M102 26 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
    `,
  },
  {
    id: 'gauge',
    colors: ['#b45309', '#d97706', '#fcd34d'],
    art: `
      <path d="M20 90 A44 44 0 0 1 108 90 Z" fill="{{W}}"/>
      <path d="M34 90 A30 30 0 0 1 94 90 Z" fill="#b45309" opacity=".9"/>
      <path d="M38 90 A26 26 0 0 1 52 67" fill="none" stroke="#22c55e" stroke-width="6" stroke-linecap="round"/>
      <path d="M76 67 A26 26 0 0 1 90 90" fill="none" stroke="#f87171" stroke-width="6" stroke-linecap="round"/>
      <path d="M64 90 L86 62" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round"/>
      <circle cx="64" cy="90" r="8" fill="{{W}}"/>
      <circle cx="64" cy="90" r="3" fill="#fbbf24"/>
      <circle cx="100" cy="30" r="2.8" fill="#fde68a"/>
    `,
  },
  {
    id: 'table',
    colors: ['#3730a3', '#4f46e5', '#a5b4fc'],
    art: `
      <rect x="22" y="26" width="84" height="76" rx="13" fill="{{W}}"/>
      <path d="M22 42 a13 13 0 0 1 13-13 H93 a13 13 0 0 1 13 13 V54 H22 Z" fill="#4338ca" opacity=".9"/>
      <circle cx="34" cy="38" r="3" fill="{{W}}"/>
      <circle cx="44" cy="38" r="3" fill="{{W}}"/>
      <circle cx="54" cy="38" r="3" fill="{{W}}"/>
      <path d="M22 68 H106 M22 82 H106 M46 54 V102 M74 54 V102" fill="none" stroke="#a5b4fc" stroke-width="3.5"/>
      <rect x="30" y="72" width="10" height="5" rx="2.5" fill="#fbbf24"/>
      <rect x="52" y="72" width="16" height="5" rx="2.5" fill="#4338ca" opacity=".6"/>
      <rect x="80" y="72" width="16" height="5" rx="2.5" fill="#f472b6"/>
      <circle cx="100" cy="26" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'search',
    colors: ['#115e59', '#0f766e', '#2dd4bf'],
    art: `
      <circle cx="53" cy="52" r="32" fill="{{W}}"/>
      <circle cx="53" cy="52" r="23" fill="#115e59"/>
      <path d="M77 76 L104 103" fill="none" stroke="#ffffff" stroke-width="14" stroke-linecap="round"/>
      <path d="M44 45 H62 M44 52 H58 M44 59 H54" fill="none" stroke="#5eead4" stroke-width="3.5" stroke-linecap="round" opacity=".9"/>
      <circle cx="47" cy="35" r="4" fill="{{W}}" opacity=".9"/>
      <path d="M104 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'calculator',
    colors: ['#334155', '#475569', '#cbd5e1'],
    art: `
      <rect x="30" y="18" width="68" height="92" rx="14" fill="{{W}}"/>
      <rect x="40" y="28" width="48" height="22" rx="6" fill="#334155"/>
      <path d="M50 34 H64 M68 44 H80" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="round" opacity=".85"/>
      <circle cx="48" cy="66" r="6" fill="#334155"/>
      <circle cx="64" cy="66" r="6" fill="#334155"/>
      <circle cx="80" cy="66" r="6" fill="#fbbf24"/>
      <circle cx="48" cy="84" r="6" fill="#334155"/>
      <circle cx="64" cy="84" r="6" fill="#fbbf24"/>
      <circle cx="80" cy="84" r="6" fill="#334155"/>
      <circle cx="48" cy="100" r="5" fill="#334155"/>
      <circle cx="64" cy="100" r="5" fill="#334155"/>
      <circle cx="80" cy="100" r="5" fill="#f87171"/>
      <path d="M98 20 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="{{W}}" opacity=".9"/>
    `,
  },
  {
    id: 'forecast',
    colors: ['#0f766e', '#0d9488', '#5eead4'],
    art: `
      <rect x="26" y="74" width="14" height="26" rx="6" fill="{{W}}"/>
      <rect x="46" y="62" width="14" height="38" rx="6" fill="{{W}}"/>
      <rect x="66" y="50" width="14" height="50" rx="6" fill="{{W}}"/>
      <rect x="86" y="38" width="14" height="62" rx="6" fill="{{W}}"/>
      <path d="M26 82 C48 74 58 56 94 32" fill="none" stroke="#fde68a" stroke-width="8" stroke-linecap="round"/>
      <path d="M82 30 H98 V46" fill="none" stroke="#fde68a" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="34" cy="28" r="2.6" fill="#ffffff" opacity=".8"/>
    `,
  },
  {
    id: 'scatter',
    colors: ['#5b21b6', '#7c3aed', '#c4b5fd'],
    art: `
      <path d="M24 24 V100 H104" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round"/>
      <path d="M36 82 L88 38" stroke="#ffffff" stroke-width="4" stroke-linecap="round" opacity=".4"/>
      <circle cx="42" cy="74" r="8" fill="{{W}}"/>
      <circle cx="58" cy="58" r="10" fill="{{W}}"/>
      <circle cx="76" cy="66" r="7" fill="{{W}}"/>
      <circle cx="88" cy="42" r="9" fill="{{W}}"/>
      <circle cx="52" cy="88" r="6" fill="{{W}}"/>
      <circle cx="92" cy="78" r="6" fill="{{W}}"/>
      <circle cx="58" cy="58" r="3.5" fill="#fbbf24"/>
      <circle cx="88" cy="42" r="3.5" fill="#fbbf24"/>
      <circle cx="42" cy="74" r="3" fill="#4f46e5"/>
      <circle cx="76" cy="66" r="2.8" fill="#f472b6"/>
      <circle cx="92" cy="78" r="2.4" fill="#22d3ee"/>
      <path d="M102 22 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'heatmap',
    colors: ['#7f1d1d', '#b91c1c', '#fca5a5'],
    art: `
      <rect x="20" y="24" width="88" height="80" rx="14" fill="{{W}}"/>
      <path d="M20 38 a14 14 0 0 1 14-14 H94 a14 14 0 0 1 14 14 V44 H20 Z" fill="#991b1b" opacity=".85"/>
      <circle cx="32" cy="35" r="3.2" fill="{{W}}"/>
      <circle cx="43" cy="35" r="3.2" fill="{{W}}"/>
      <rect x="31" y="54" width="13" height="13" rx="4" fill="#fde68a"/>
      <rect x="48" y="54" width="13" height="13" rx="4" fill="#fdba74"/>
      <rect x="65" y="54" width="13" height="13" rx="4" fill="#fb923c"/>
      <rect x="82" y="54" width="15" height="13" rx="4" fill="#dc2626"/>
      <rect x="31" y="72" width="13" height="13" rx="4" fill="#fef08a"/>
      <rect x="48" y="72" width="13" height="13" rx="4" fill="#fbbf24"/>
      <rect x="65" y="72" width="13" height="13" rx="4" fill="#f87171"/>
      <rect x="82" y="72" width="15" height="13" rx="4" fill="#ef4444"/>
      <rect x="31" y="90" width="13" height="13" rx="4" fill="#fde68a"/>
      <rect x="48" y="90" width="13" height="13" rx="4" fill="#fb923c"/>
      <rect x="65" y="90" width="13" height="13" rx="4" fill="#dc2626"/>
      <rect x="82" y="90" width="15" height="13" rx="4" fill="#991b1b"/>
      <path d="M103 17 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="#fde68a"/>
    `,
  },
  {
    id: 'cluster',
    colors: ['#365314', '#4d7c0f', '#bef264'],
    art: `
      <circle cx="36" cy="42" r="19" fill="{{W}}"/>
      <circle cx="90" cy="50" r="17" fill="{{W}}"/>
      <circle cx="58" cy="88" r="21" fill="{{W}}"/>
      <path d="M48 54 L72 62 M50 66 L54 72 M84 60 L68 74" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round" opacity=".45"/>
      <circle cx="30" cy="36" r="4.5" fill="#fbbf24"/>
      <circle cx="41" cy="46" r="4.5" fill="#8b5cf6"/>
      <circle cx="35" cy="52" r="3.5" fill="#22d3ee"/>
      <circle cx="84" cy="44" r="4" fill="#f472b6"/>
      <circle cx="95" cy="54" r="4" fill="#fbbf24"/>
      <circle cx="52" cy="82" r="5" fill="#8b5cf6"/>
      <circle cx="65" cy="90" r="4" fill="#22d3ee"/>
      <circle cx="58" cy="72" r="3.5" fill="#f472b6"/>
      <path d="M102 25 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },

  // ── 办公与业务 ──────────────────────────────────────────────
  {
    id: 'doc',
    colors: ['#1e40af', '#2563eb', '#93c5fd'],
    art: `
      <path d="M32 20 H72 L96 44 V104 H32 Z" fill="{{W}}"/>
      <path d="M72 20 L96 44 H82 a10 10 0 0 1-10-10 Z" fill="#dbeafe"/>
      <path d="M42 54 H76 M42 66 H70 M42 78 H76 M42 90 H62" fill="none" stroke="#60a5fa" stroke-width="5" stroke-linecap="round" opacity=".8"/>
      <circle cx="84" cy="90" r="6" fill="#fbbf24"/>
      <path d="M104 26 l2 5.2 5.2 2 -5.2 2 -2 5.2 -2-5.2 -5.2-2 5.2-2z" fill="{{W}}" opacity=".9"/>
    `,
  },
  {
    id: 'mail',
    colors: ['#0e7490', '#0891b2', '#67e8f9'],
    art: `
      <rect x="34" y="22" width="60" height="28" rx="6" fill="{{W}}"/>
      <path d="M20 42 a12 12 0 0 1 12-12 H96 a12 12 0 0 1 12 12 V90 a12 12 0 0 1-12 12 H32 a12 12 0 0 1-12-12 Z" fill="{{W}}"/>
      <path d="M25 42 L64 70 L103 42" fill="none" stroke="#0e7490" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="64" cy="70" r="7" fill="#fbbf24"/>
      <path d="M64 63 l2 4.8 5.2 1.4 -4 3.5 1.1 5.2 -4.3-2.7 -4.3 2.7 1.1-5.2 -4-3.5 5.2-1.4z" fill="#ffffff"/>
    `,
  },
  {
    id: 'calendar',
    colors: ['#9a3412', '#ea580c', '#fdba74'],
    art: `
      <rect x="24" y="28" width="80" height="76" rx="13" fill="{{W}}"/>
      <path d="M24 44 a13 13 0 0 1 13-13 H91 a13 13 0 0 1 13 13 V52 H24 Z" fill="#7c2d12" opacity=".85"/>
      <rect x="42" y="18" width="9" height="22" rx="4.5" fill="{{W}}"/>
      <rect x="78" y="18" width="9" height="22" rx="4.5" fill="{{W}}"/>
      <path d="M24 52 H104" stroke="#7c2d12" stroke-width="3" opacity=".3"/>
      <circle cx="42" cy="66" r="4.5" fill="#fbbf24"/>
      <circle cx="64" cy="66" r="4.5" fill="#fbbf24"/>
      <circle cx="86" cy="66" r="4.5" fill="#fbbf24" opacity=".5"/>
      <circle cx="42" cy="82" r="4.5" fill="#fb923c"/>
      <circle cx="64" cy="82" r="4.5" fill="#fb923c"/>
      <circle cx="86" cy="82" r="4.5" fill="#fdba74" opacity=".7"/>
      <path d="M39 92 l4 4 7-7" fill="none" stroke="#ea580c" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
    `,
  },
  {
    id: 'checklist',
    colors: ['#115e59', '#0f766e', '#5eead4'],
    art: `
      <rect x="26" y="28" width="76" height="78" rx="12" fill="{{W}}"/>
      <rect x="44" y="16" width="40" height="22" rx="9" fill="{{W}}"/>
      <rect x="52" y="22" width="24" height="8" rx="4" fill="#0f766e"/>
      <circle cx="45" cy="56" r="8" fill="#0f766e"/>
      <path d="M41 56 l3 3 6-7" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="45" cy="76" r="8" fill="#fbbf24"/>
      <path d="M41 76 l3 3 6-7" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="45" cy="94" r="6" fill="#0f766e" opacity=".35"/>
      <rect x="60" y="53" width="30" height="6" rx="3" fill="#14b8a6"/>
      <rect x="60" y="73" width="24" height="6" rx="3" fill="#14b8a6" opacity=".75"/>
      <rect x="60" y="91" width="30" height="6" rx="3" fill="#14b8a6" opacity=".5"/>
    `,
  },
  {
    id: 'users',
    colors: ['#5b21b6', '#7c3aed', '#c4b5fd'],
    art: `
      <circle cx="34" cy="52" r="13" fill="{{W}}" opacity=".8"/>
      <path d="M16 96 C16 80 26 72 40 72 C50 72 56 78 58 86 Z" fill="{{W}}" opacity=".75"/>
      <circle cx="94" cy="52" r="13" fill="{{W}}" opacity=".8"/>
      <path d="M72 88 C74 78 82 72 94 72 C108 72 116 80 116 96 Z" fill="{{W}}" opacity=".75"/>
      <circle cx="64" cy="40" r="16" fill="{{W}}"/>
      <path d="M32 98 C32 80 46 68 64 68 C82 68 96 80 96 98 Z" fill="{{W}}"/>
      <circle cx="64" cy="84" r="5" fill="#fbbf24"/>
      <circle cx="34" cy="52" r="4" fill="#8b5cf6" opacity=".55"/>
      <circle cx="94" cy="52" r="4" fill="#f472b6" opacity=".65"/>
      <path d="M102 25 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'briefcase',
    colors: ['#78350f', '#b45309', '#fbbf24'],
    art: `
      <rect x="20" y="42" width="88" height="58" rx="13" fill="{{W}}"/>
      <path d="M48 42 V34 a10 10 0 0 1 10-10 H70 a10 10 0 0 1 10 10 V42" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <path d="M20 64 H108" stroke="#78350f" stroke-width="4" opacity=".55"/>
      <rect x="42" y="54" width="16" height="20" rx="5" fill="#fbbf24"/>
      <rect x="70" y="54" width="16" height="20" rx="5" fill="#fbbf24"/>
      <circle cx="50" cy="64" r="3.5" fill="#78350f"/>
      <circle cx="78" cy="64" r="3.5" fill="#78350f"/>
      <path d="M102 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="{{W}}" opacity=".9"/>
    `,
  },
  {
    id: 'target',
    colors: ['#7f1d1d', '#b91c1c', '#f87171'],
    art: `
      <circle cx="62" cy="68" r="39" fill="{{W}}"/>
      <circle cx="62" cy="68" r="30" fill="#b91c1c"/>
      <circle cx="62" cy="68" r="21" fill="{{W}}"/>
      <circle cx="62" cy="68" r="12" fill="#b91c1c"/>
      <circle cx="62" cy="68" r="5" fill="#fde68a"/>
      <path d="M64 66 L102 28" fill="none" stroke="#fbbf24" stroke-width="6" stroke-linecap="round"/>
      <path d="M90 20 L106 16 L102 32 Z" fill="{{W}}"/>
      <path d="M26 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'presentation',
    colors: ['#9a3412', '#ea580c', '#fdba74'],
    art: `
      <rect x="20" y="20" width="88" height="56" rx="9" fill="{{W}}"/>
      <rect x="28" y="28" width="72" height="40" rx="5" fill="#7c2d12" opacity=".9"/>
      <rect x="40" y="46" width="10" height="16" rx="3" fill="#fbbf24"/>
      <rect x="55" y="40" width="10" height="22" rx="3" fill="#22d3ee"/>
      <rect x="70" y="34" width="10" height="28" rx="3" fill="#f472b6"/>
      <path d="M68 76 V98" fill="none" stroke="#ffffff" stroke-width="7" stroke-linecap="round"/>
      <ellipse cx="68" cy="102" rx="24" ry="7" fill="{{W}}"/>
      <path d="M54 102 H82" stroke="#9a3412" stroke-width="3" stroke-linecap="round" opacity=".45"/>
      <circle cx="103" cy="22" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'feedback',
    colors: ['#0e7490', '#0891b2', '#67e8f9'],
    art: `
      <rect x="18" y="26" width="92" height="62" rx="18" fill="{{W}}"/>
      <path d="M38 88 L34 106 L58 88 Z" fill="{{W}}"/>
      <path d="M0 -10 L2.4 -3.3 L9.5 -3.1 L3.8 1.2 L5.9 8 L0 4 L-5.9 8 L-3.8 1.2 L-9.5 -3.1 L-2.4 -3.3 Z" fill="#fde68a" transform="translate(34 58) scale(.9)"/>
      <path d="M0 -10 L2.4 -3.3 L9.5 -3.1 L3.8 1.2 L5.9 8 L0 4 L-5.9 8 L-3.8 1.2 L-9.5 -3.1 L-2.4 -3.3 Z" fill="#fde68a" transform="translate(49 58) scale(.9)"/>
      <path d="M0 -10 L2.4 -3.3 L9.5 -3.1 L3.8 1.2 L5.9 8 L0 4 L-5.9 8 L-3.8 1.2 L-9.5 -3.1 L-2.4 -3.3 Z" fill="#fde68a" transform="translate(64 58) scale(.9)"/>
      <path d="M0 -10 L2.4 -3.3 L9.5 -3.1 L3.8 1.2 L5.9 8 L0 4 L-5.9 8 L-3.8 1.2 L-9.5 -3.1 L-2.4 -3.3 Z" fill="#fde68a" transform="translate(79 58) scale(.9)"/>
      <path d="M0 -10 L2.4 -3.3 L9.5 -3.1 L3.8 1.2 L5.9 8 L0 4 L-5.9 8 L-3.8 1.2 L-9.5 -3.1 L-2.4 -3.3 Z" fill="#fde68a" transform="translate(94 58) scale(.9)"/>
      <circle cx="24" cy="40" r="3" fill="#5eead4"/>
      <circle cx="104" cy="40" r="3" fill="#5eead4"/>
    `,
  },
  {
    id: 'meeting',
    colors: ['#334155', '#475569', '#94a3b8'],
    art: `
      <rect x="40" y="20" width="64" height="78" rx="10" fill="{{W}}" opacity=".65"/>
      <rect x="28" y="28" width="68" height="78" rx="12" fill="{{W}}"/>
      <rect x="44" y="16" width="8" height="22" rx="4" fill="#fbbf24"/>
      <rect x="62" y="14" width="8" height="22" rx="4" fill="#fbbf24"/>
      <rect x="80" y="16" width="8" height="22" rx="4" fill="#fbbf24"/>
      <path d="M42 54 H82 M42 66 H74 M42 78 H82 M42 90 H64" stroke="#64748b" stroke-width="5" stroke-linecap="round" opacity=".7"/>
      <circle cx="88" cy="92" r="13" fill="#fbbf24"/>
      <path d="M88 84 V92 L94 96" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="34" cy="56" r="3" fill="#0ea5e9"/>
    `,
  },
  {
    id: 'recruit',
    colors: ['#9f1239', '#e11d48', '#fb7185'],
    art: `
      <rect x="32" y="34" width="64" height="74" rx="13" fill="{{W}}"/>
      <rect x="50" y="18" width="28" height="20" rx="6" fill="{{W}}"/>
      <rect x="58" y="24" width="12" height="7" rx="3.5" fill="#9f1239"/>
      <circle cx="64" cy="60" r="13" fill="#be123c"/>
      <path d="M42 98 C42 82 51 76 64 76 C77 76 86 82 86 98 Z" fill="#be123c" opacity=".9"/>
      <path d="M96 26 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="#fde68a"/>
      <path d="M96 94 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" fill="{{W}}" opacity=".9"/>
    `,
  },

  // ── 内容与创意 ──────────────────────────────────────────────
  {
    id: 'pen',
    colors: ['#3730a3', '#4f46e5', '#a5b4fc'],
    art: `
      <path d="M92 22 L106 36 L58 88 L36 94 L42 72 Z" fill="{{W}}"/>
      <path d="M36 94 L44 74 L56 86 Z" fill="#7c3aed"/>
      <path d="M92 22 L106 36" stroke="#fbbf24" stroke-width="5" stroke-linecap="round"/>
      <path d="M28 110 C22 103 25 97 29 91 C33 97 35 103 28 110 Z" fill="#fde68a"/>
      <path d="M32 24 l2 5.2 5.2 2 -5.2 2 -2 5.2 -2-5.2 -5.2-2 5.2-2z" fill="{{W}}" opacity=".9"/>
      <circle cx="98" cy="52" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'camera',
    colors: ['#1e293b', '#334155', '#94a3b8'],
    art: `
      <rect x="20" y="42" width="88" height="56" rx="15" fill="{{W}}"/>
      <path d="M42 42 L52 28 H76 L86 42 Z" fill="{{W}}"/>
      <rect x="86" y="50" width="12" height="8" rx="4" fill="#fbbf24"/>
      <circle cx="64" cy="70" r="23" fill="#1e293b"/>
      <circle cx="64" cy="70" r="16" fill="#0ea5e9"/>
      <circle cx="64" cy="70" r="7" fill="{{W}}" opacity=".75"/>
      <circle cx="56" cy="61" r="3.5" fill="#ffffff" opacity=".8"/>
      <path d="M30 54 H40" stroke="#64748b" stroke-width="5" stroke-linecap="round" opacity=".6"/>
      <path d="M105 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'music',
    colors: ['#6d28d9', '#7c3aed', '#d8b4fe'],
    art: `
      <ellipse cx="42" cy="88" rx="15" ry="12" transform="rotate(-18 42 88)" fill="{{W}}"/>
      <ellipse cx="84" cy="80" rx="15" ry="12" transform="rotate(-18 84 80)" fill="{{W}}"/>
      <path d="M55 86 V38 L96 28 V78" fill="none" stroke="#ffffff" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>
      <path d="M55 38 L96 28 V44 L55 54 Z" fill="{{W}}"/>
      <path d="M78 62 C78 50 88 44 100 42" fill="none" stroke="#fde68a" stroke-width="4" stroke-linecap="round" opacity=".75"/>
      <circle cx="101" cy="24" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'book',
    colors: ['#115e59', '#0f766e', '#5eead4'],
    art: `
      <path d="M18 40 C34 32 52 36 64 46 V102 C52 92 34 88 18 96 Z" fill="{{W}}"/>
      <path d="M110 40 C94 32 76 36 64 46 V102 C76 92 94 88 110 96 Z" fill="{{W}}"/>
      <path d="M64 46 V102" stroke="#0f766e" stroke-width="4" stroke-linecap="round" opacity=".7"/>
      <path d="M30 52 C40 50 48 52 56 56 M30 64 C40 62 48 64 56 68 M30 76 C40 74 48 76 56 80" fill="none" stroke="#0f766e" stroke-width="3.5" stroke-linecap="round" opacity=".55"/>
      <path d="M72 56 C80 52 90 50 100 52 M72 68 C80 64 90 62 100 64 M72 80 C80 76 90 74 100 76" fill="none" stroke="#0f766e" stroke-width="3.5" stroke-linecap="round" opacity=".4"/>
      <path d="M74 40 V66 L80 60 L86 66 V40 Z" fill="#fbbf24" opacity=".95"/>
      <circle cx="102" cy="28" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'mic',
    colors: ['#0e7490', '#0891b2', '#7dd3fc'],
    art: `
      <rect x="50" y="18" width="28" height="50" rx="14" fill="{{W}}"/>
      <path d="M38 58 V64 a26 26 0 0 0 52 0 V58" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
      <rect x="60" y="84" width="8" height="16" rx="4" fill="{{W}}"/>
      <rect x="44" y="96" width="40" height="9" rx="4.5" fill="{{W}}"/>
      <path d="M30 36 C24 44 24 54 30 62 M98 36 C104 44 104 54 98 62" fill="none" stroke="#fde68a" stroke-width="4" stroke-linecap="round" opacity=".8"/>
      <circle cx="88" cy="28" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'film',
    colors: ['#78350f', '#b45309', '#fdba74'],
    art: `
      <rect x="24" y="52" width="80" height="42" rx="9" fill="{{W}}"/>
      <path d="M26 34 L100 26 L102 42 L28 50 Z" fill="{{W}}"/>
      <path d="M36 44 L46 56 M56 40 L66 52 M76 36 L86 48" fill="none" stroke="#78350f" stroke-width="5" stroke-linecap="round" opacity=".55"/>
      <circle cx="64" cy="74" r="16" fill="#fbbf24"/>
      <path d="M59 67 L72 74 L59 81 Z" fill="#ffffff"/>
      <circle cx="34" cy="64" r="3.5" fill="#78350f"/>
      <circle cx="34" cy="82" r="3.5" fill="#78350f"/>
      <path d="M88 20 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'audio',
    colors: ['#0e7490', '#0891b2', '#67e8f9'],
    art: `
      <circle cx="64" cy="64" r="40" fill="{{W}}"/>
      <circle cx="64" cy="64" r="32" fill="#0e7490"/>
      <rect x="43" y="56" width="6" height="16" rx="3" fill="{{W}}"/>
      <rect x="51" y="50" width="6" height="28" rx="3" fill="{{W}}"/>
      <rect x="59" y="42" width="6" height="44" rx="3" fill="{{W}}"/>
      <rect x="67" y="42" width="6" height="44" rx="3" fill="{{W}}"/>
      <rect x="75" y="50" width="6" height="28" rx="3" fill="{{W}}"/>
      <rect x="83" y="56" width="6" height="16" rx="3" fill="{{W}}"/>
      <circle cx="100" cy="27" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'slide',
    colors: ['#9a3412', '#ea580c', '#fdba74'],
    art: `
      <rect x="34" y="22" width="76" height="54" rx="10" fill="{{W}}" opacity=".65"/>
      <rect x="20" y="38" width="88" height="58" rx="11" fill="{{W}}"/>
      <rect x="28" y="46" width="72" height="42" rx="6" fill="#7c2d12" opacity=".88"/>
      <rect x="40" y="66" width="10" height="14" rx="3" fill="#fbbf24"/>
      <rect x="56" y="58" width="10" height="22" rx="3" fill="#22d3ee"/>
      <rect x="72" y="50" width="10" height="30" rx="3" fill="#f472b6"/>
      <path d="M32 96 H96" stroke="#9a3412" stroke-width="4" stroke-linecap="round" opacity=".4"/>
      <circle cx="105" cy="24" r="2.8" fill="#fde68a"/>
    `,
  },
  {
    id: 'edit',
    colors: ['#115e59', '#0f766e', '#5eead4'],
    art: `
      <rect x="24" y="24" width="72" height="84" rx="13" fill="{{W}}"/>
      <path d="M36 42 H74 M36 54 H68 M36 66 H74 M36 78 H58" fill="none" stroke="#0f766e" stroke-width="5" stroke-linecap="round" opacity=".65"/>
      <path d="M82 48 L102 28 L110 36 L90 56 Z" fill="#fbbf24"/>
      <path d="M82 48 L78 58 L90 56 Z" fill="#78350f"/>
      <path d="M102 28 L110 36" stroke="#78350f" stroke-width="3" stroke-linecap="round" opacity=".6"/>
      <path d="M88 34 L104 50" stroke="#ffffff" stroke-width="3" stroke-linecap="round" opacity=".8"/>
      <circle cx="96" cy="88" r="10" fill="#fbbf24"/>
      <path d="M91 88 l3.5 3.5 6-7" fill="none" stroke="#ffffff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M14 18 l1.6 4.4 4.4 1.6 -4.4 1.6 -1.6 4.4 -1.6-4.4 -4.4-1.6 4.4-1.6z" fill="{{W}}" opacity=".9"/>
    `,
  },
  {
    id: 'color',
    colors: ['#9f1239', '#db2777', '#f9a8d4'],
    art: `
      <rect x="22" y="28" width="84" height="72" rx="16" fill="{{W}}"/>
      <circle cx="48" cy="64" r="18" fill="#fbbf24" opacity=".92"/>
      <circle cx="64" cy="64" r="18" fill="#22d3ee" opacity=".82"/>
      <circle cx="80" cy="64" r="18" fill="#f472b6" opacity=".82"/>
      <circle cx="42" cy="58" r="4" fill="{{W}}" opacity=".8"/>
      <circle cx="58" cy="58" r="4" fill="{{W}}" opacity=".8"/>
      <circle cx="74" cy="58" r="4" fill="{{W}}" opacity=".8"/>
      <path d="M100 22 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="{{W}}" opacity=".9"/>
      <circle cx="106" cy="44" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'podcast',
    colors: ['#3730a3', '#4f46e5', '#a5b4fc'],
    art: `
      <path d="M26 72 V58 C26 36 43 20 64 20 C85 20 102 36 102 58 V72" fill="none" stroke="#ffffff" stroke-width="12" stroke-linecap="round"/>
      <rect x="16" y="64" width="22" height="38" rx="11" fill="{{W}}"/>
      <rect x="90" y="64" width="22" height="38" rx="11" fill="{{W}}"/>
      <rect x="26" y="64" width="6" height="38" rx="3" fill="#4f46e5" opacity=".35"/>
      <rect x="96" y="64" width="6" height="38" rx="3" fill="#4f46e5" opacity=".35"/>
      <circle cx="64" cy="86" r="14" fill="#fbbf24"/>
      <rect x="59" y="74" width="10" height="18" rx="5" fill="{{W}}"/>
      <path d="M55 86 V88 a9 9 0 0 0 18 0 V86" fill="none" stroke="#ffffff" stroke-width="3" stroke-linecap="round"/>
      <path d="M64 97 V103 M56 103 H72" fill="none" stroke="#ffffff" stroke-width="3" stroke-linecap="round"/>
      <path d="M104 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },

  // ── 生活与服务 ──────────────────────────────────────────────
  {
    id: 'cart',
    colors: ['#b45309', '#d97706', '#fcd34d'],
    art: `
      <path d="M22 30 H38 L48 78" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M48 46 H108 L99 80 H56 Z" fill="{{W}}"/>
      <circle cx="60" cy="96" r="9" fill="{{W}}"/>
      <circle cx="92" cy="96" r="9" fill="{{W}}"/>
      <circle cx="60" cy="96" r="3.5" fill="#b45309"/>
      <circle cx="92" cy="96" r="3.5" fill="#b45309"/>
      <circle cx="68" cy="60" r="7" fill="#f472b6" opacity=".85"/>
      <circle cx="82" cy="64" r="8" fill="#22d3ee" opacity=".85"/>
      <path d="M70 74 H90" stroke="#b45309" stroke-width="4" stroke-linecap="round" opacity=".45"/>
      <path d="M104 24 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'plane',
    colors: ['#075985', '#0284c7', '#7dd3fc'],
    art: `
      <path d="M64 12 C73 12 79 27 79 44 V54 L108 74 V87 L79 75 V92 L91 102 V110 L64 101 L37 110 V102 L49 92 V75 L20 87 V74 L49 54 V44 C49 27 55 12 64 12 Z" fill="{{W}}"/>
      <ellipse cx="64" cy="34" rx="7" ry="10" fill="#075985" opacity=".8"/>
      <path d="M64 54 V72" stroke="#0369a1" stroke-width="4" stroke-linecap="round" opacity=".5"/>
      <circle cx="28" cy="28" r="7" fill="{{W}}"/>
      <circle cx="100" cy="36" r="4" fill="{{W}}"/>
      <circle cx="104" cy="24" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'clock',
    colors: ['#3730a3', '#4f46e5', '#a5b4fc'],
    art: `
      <circle cx="64" cy="68" r="40" fill="{{W}}"/>
      <circle cx="64" cy="68" r="32" fill="#4338ca" opacity=".18"/>
      <circle cx="64" cy="68" r="32" fill="none" stroke="#4338ca" stroke-width="3" opacity=".35"/>
      <rect x="36" y="18" width="12" height="18" rx="6" fill="{{W}}"/>
      <rect x="80" y="18" width="12" height="18" rx="6" fill="{{W}}"/>
      <path d="M64 68 V42 M64 68 L82 78" fill="none" stroke="#312e81" stroke-width="7" stroke-linecap="round"/>
      <circle cx="64" cy="68" r="6" fill="#fbbf24"/>
      <path d="M64 40 V45 M64 91 V96 M36 68 H41 M87 68 H92" stroke="#4338ca" stroke-width="3" stroke-linecap="round" opacity=".65"/>
      <circle cx="100" cy="30" r="2.6" fill="#fde68a"/>
    `,
  },
  {
    id: 'home',
    colors: ['#166534', '#16a34a', '#86efac'],
    art: `
      <rect x="80" y="26" width="12" height="28" rx="4" fill="{{W}}"/>
      <path d="M18 62 L64 24 L110 62 L102 72 H26 Z" fill="{{W}}"/>
      <path d="M30 66 H98 V100 a8 8 0 0 1-8 8 H38 a8 8 0 0 1-8-8 Z" fill="{{W}}"/>
      <rect x="54" y="78" width="20" height="30" rx="6" fill="#166534"/>
      <rect x="36" y="76" width="12" height="14" rx="4" fill="#fbbf24"/>
      <rect x="80" y="76" width="12" height="14" rx="4" fill="#fbbf24"/>
      <circle cx="95" cy="84" r="3.5" fill="#22d3ee"/>
      <circle cx="64" cy="18" r="3" fill="#fde68a"/>
      <path d="M97 18 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'car',
    colors: ['#1e293b', '#334155', '#94a3b8'],
    art: `
      <path d="M14 82 C14 71 21 66 31 64 L45 45 C50 38 57 36 64 36 H78 C86 36 92 40 96 48 L105 64 C112 66 116 71 116 79 V90 H14 Z" fill="{{W}}"/>
      <path d="M55 45 H64 V62 H42 Z" fill="#1e293b"/>
      <path d="M69 45 H77 C82 45 86 48 88 53 L90 62 H69 Z" fill="#1e293b"/>
      <circle cx="40" cy="90" r="13" fill="#1e293b"/>
      <circle cx="96" cy="90" r="13" fill="#1e293b"/>
      <circle cx="40" cy="90" r="5" fill="{{W}}"/>
      <circle cx="96" cy="90" r="5" fill="{{W}}"/>
      <rect x="104" y="72" width="9" height="7" rx="3.5" fill="#fbbf24"/>
      <rect x="16" y="72" width="8" height="7" rx="3.5" fill="#f87171"/>
      <path d="M36 64 H52" stroke="#64748b" stroke-width="3" stroke-linecap="round" opacity=".7"/>
    `,
  },
  {
    id: 'fitness',
    colors: ['#065f46', '#059669', '#6ee7b7'],
    art: `
      <rect x="52" y="56" width="24" height="16" rx="6" fill="{{W}}"/>
      <rect x="34" y="40" width="18" height="48" rx="8" fill="{{W}}"/>
      <rect x="76" y="40" width="18" height="48" rx="8" fill="{{W}}"/>
      <rect x="20" y="48" width="14" height="32" rx="6" fill="{{W}}"/>
      <rect x="94" y="48" width="14" height="32" rx="6" fill="{{W}}"/>
      <path d="M52 64 H76" stroke="#065f46" stroke-width="4" stroke-linecap="round" opacity=".5"/>
      <path d="M26 64 H34 M82 64 H90" stroke="#fbbf24" stroke-width="5" stroke-linecap="round"/>
      <path d="M103 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'map',
    colors: ['#0f766e', '#0d9488', '#5eead4'],
    art: `
      <path d="M14 34 L44 24 L84 38 L114 28 V94 L84 104 L44 90 L14 100 Z" fill="{{W}}"/>
      <path d="M44 24 V90 M84 38 V104" fill="none" stroke="#0f766e" stroke-width="3.5" opacity=".45"/>
      <path d="M26 76 C40 66 50 74 62 64 C72 56 84 62 92 52" fill="none" stroke="#0f766e" stroke-width="5" stroke-linecap="round" stroke-dasharray="2 12"/>
      <circle cx="26" cy="76" r="6" fill="#22d3ee"/>
      <circle cx="92" cy="52" r="8" fill="#fbbf24"/>
      <circle cx="92" cy="52" r="3" fill="{{W}}"/>
      <path d="M98 22 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="#fde68a"/>
    `,
  },
  {
    id: 'weather',
    colors: ['#075985', '#0284c7', '#7dd3fc'],
    art: `
      <circle cx="44" cy="48" r="20" fill="#fde047"/>
      <path d="M44 14 V24 M18 22 L25 29 M70 22 L63 29 M10 48 H20" fill="none" stroke="#fde68a" stroke-width="5" stroke-linecap="round"/>
      <path d="M40 98 C24 98 18 82 28 72 C27 59 40 50 53 55 C61 38 88 42 92 60 C106 58 116 70 112 84 C113 94 102 100 90 98 Z" fill="{{W}}"/>
      <circle cx="60" cy="74" r="5" fill="#0369a1" opacity=".4"/>
      <circle cx="78" cy="84" r="4" fill="{{W}}" opacity=".7"/>
      <path d="M102 28 l1.8 4.8 4.8 1.8 -4.8 1.8 -1.8 4.8 -1.8-4.8 -4.8-1.8 4.8-1.8z" fill="{{W}}" opacity=".9"/>
    `,
  },
];
