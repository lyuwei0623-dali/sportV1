const icons={
  chat:'M21 11c0 4.7-4.6 8.2-10.2 8.2L6 22l.8-3.8C4.4 17 3 14.3 3 11a9 8 0 0 1 18 0ZM8 11h.2m3.7 0h.2m3.7 0h.2',
  board:'M3 4h7v7H3zM14 4h7v7h-7zM3 15h7v6H3zM14 15h7v6h-7z',
  chart:'M3 19h18M5 15v-4M12 15V5M19 15V8',
  pulse:'M2 12h5l3-9 4 18 3-9h5',
  time:'M4 5v5h5M4 10a8.5 8.5 0 1 1 1 7M12 7v5l3 2',
  bell:'M5 10a7 7 0 0 1 14 0v4l2 3H3l2-3zM10 20q2 2 4 0',
  down:'M6 9l6 6 6-6',left:'M15 6l-6 6 6 6',right:'M9 6l6 6-6 6',
  calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM7 3v4m10-4v4M3 10h18m-13 5h2m4 0h2',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  star:'M12 2.5l3.1 6.2 6.9 1-5 4.8 1.2 6.9L12 18l-6.2 3.4L7 14.5l-5-4.8 6.9-1z',
  cup:'M6 4h12v4q0 8-6 8t-6-8ZM6 6H2q0 7 5 7m11-7h4q0 7-5 7M12 16v4m-5 1h10',
  ball:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M5 5l14 14M5 19L19 5M2 10q10 2 12 12M10 2q2 10 12 12',
  baseball:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M6 4q7 8 0 16M18 4q-7 8 0 16M7 9l3-1M7 15l3 1M17 9l-3-1M17 15l-3 1',
  soccer:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 7l5 4-2 5H9l-2-5zM12 7V2M7 11L3 9m14 2 4-2M9 16l-3 4m9-4 3 4',
  user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21q0-7 8-7t8 7',
  cross:'M6 6l12 12M6 18L18 6',crown:'M3 6l5 5 4-7 4 7 5-5-2 12H5zM6 21h12',
  trend:'M3 17l6-6 4 3 8-9m-6 0h6v6',check:'M5 12l5 5L20 7',
  alert:'M12 7v6m0 3v1M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0',
  list:'M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11',
  medical:'M4 8h16v13H4zM9 8V4h6v4M9 14h6m-3-3v6',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6'
};
function icon(k,s=19,fill=false){return `<svg aria-hidden="true" width="${s}" height="${s}" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="${fill?'currentColor':'none'}"><path d="${icons[k]}"/></svg>`}
const teams={
GSW:['金州勇士','#3876e8','#ffc745','勇士'],LAL:['洛杉磯湖人','#a36aeb','#ffca36','湖人'],
BOS:['波士頓塞爾提克','#10ab74','#f6f5e8','塞爾提克'],NYK:['紐約尼克','#ef8439','#3979e7','尼克'],
DEN:['丹佛金塊','#345985','#f9bf46','金塊'],PHX:['鳳凰城太陽','#ea7638','#59358f','太陽'],
DAL:['達拉斯獨行俠','#278fcf','#eee','獨行俠'],MIA:['邁阿密熱火','#df3855','#f9b934','熱火'],
MCI:['曼城','#67b9df','#ecf4ff'],ARS:['兵工廠','#d33a53','#f8d393'],RMA:['皇家馬德里','#5165af','#f4cb65'],BAR:['巴塞隆納','#ab314d','#366ad1'],
BVB:['多特蒙德','#eabc21','#17171f'],BAY:['拜仁慕尼黑','#d32e50','#628bee'],INT:['國際米蘭','#2873cc','#e5e5ef'],MIL:['AC 米蘭','#b01838','#fff'],LYO:['里昂','#27459b','#eceaea'],PSG:['巴黎聖日耳曼','#2960b1','#dd3252'],
NYY:['紐約洋基','#415c90','#fafafa','洋基'],LAD:['洛杉磯道奇','#3f75db','#fff','道奇'],SD:['聖地牙哥教士','#87613d','#ffcd52','教士'],SF:['舊金山巨人','#eb783b','#fff','巨人']};
const art={
GSW:`<circle cx="50" cy="50" r="45" fill="#ffc331" stroke="#3266c6" stroke-width="3"/><circle cx="50" cy="50" r="39" fill="#1855b1"/><g fill="none" stroke="#ffc331" stroke-width="2"><path d="M12 59Q36 49 45 18Q55 55 89 55M12 65L88 44M16 72L87 47M23 57v5m6-9v7m6-14v13m19-21v14m6-7v6m6-1v1"/><path stroke-width="4" d="M42 86L43 20h5l2 70"/><path d="M40 36h10m-10 8h10m-10 8h10m-10 15h11m-11 6h11M15 66l8 5 6-9 6 6 7-10 9 6 8-11 6 5 6-9 7 5"/></g>`,
LAL:`<circle cx="54" cy="50" r="39" fill="#ffbf2c" stroke="#ffdb75" stroke-width="2"/><g stroke="#653582" stroke-width="1.8" fill="none"><path d="M20 33q32 12 69 33M21 71Q60 61 80 20M38 14Q73 25 69 86M15 50Q51 56 58 11M44 88Q30 66 45 40"/></g><g transform="rotate(-10 50 50)" font-family="Georgia,serif" font-weight="900" font-style="italic" fill="#542478"><path d="M2 41h36L4 44M0 48h42L3 51M1 56h34L4 59"/><text x="56" y="39" font-size="10" text-anchor="middle">LOS ANGELES</text><text x="51" y="61" text-anchor="middle" font-size="25" stroke="#fff" stroke-width="2.5" paint-order="stroke" textLength="93" lengthAdjust="spacingAndGlyphs">LAKERS</text></g>`,
BOS:`<circle cx="50" cy="50" r="45" fill="#008958" stroke="#f4eee1" stroke-width="3"/><circle cx="50" cy="50" r="33" fill="#f9f5e8"/><g fill="#098655"><path d="M49 54C11 70 14 28 38 39 28 17 68 17 60 39 82 23 92 66 55 55L65 72 58 75Z"/></g><text x="50" y="15" font-size="9" text-anchor="middle" fill="white" letter-spacing="2">BOSTON</text><text x="50" y="89" font-size="10" text-anchor="middle" fill="white" letter-spacing="1">CELTICS</text>`,
NYK:`<path d="M4 29L50 90 96 29 50 10Z" fill="#b8c3cf" stroke="#406cb7" stroke-width="4"/><circle cx="50" cy="55" r="26" fill="#f78323" stroke="#194d9e" stroke-width="3"/><path d="M24 55h52M50 30v50M32 37Q54 51 32 73M68 37Q46 51 68 73" stroke="#194d9e" stroke-width="2" fill="none"/><text x="50" y="43" font-size="26" font-weight="1000" fill="#ff8a2d" stroke="#14357c" stroke-width="6" paint-order="stroke" text-anchor="middle" textLength="90" lengthAdjust="spacingAndGlyphs">KNICKS</text>`};
function badge(id,s=76){
const [,c,d]=teams[id];
return `<svg width="${s}" height="${s}" viewBox="0 0 100 100" aria-hidden="true" class="badge">${art[id]||`<path d="M50 4L91 18V44Q89 74 50 96 11 74 9 44V18Z" fill="${c}" stroke="${d}" stroke-width="4"/><path d="M50 13L82 24V45Q80 68 50 85 20 68 18 45V24Z" fill="#101525" stroke="${d}" stroke-width="2"/><path d="M32 63h36L50 77Z" fill="${c}"/><text x="50" y="36" font-size="15" text-anchor="middle" fill="${d}">★</text><text x="50" y="57" font-family="Arial,sans-serif" font-weight="900" font-size="23" text-anchor="middle" fill="#fff">${id.startsWith('T')?teams[id][0].replace(/&[^;]+;/g,'').slice(0,2):id}</text>`}</svg>`}
function leagueIcon(l){
if(l==='NBA')return '<svg width="16" height="24" viewBox="0 0 16 24" aria-hidden="true"><rect x="1" y="1" width="14" height="22" rx="3" fill="#285da5" stroke="white"/><path fill="#dc3041" d="M8 1h4q3 0 3 3v16q0 3-3 3h-2L7 12Z"/><circle cx="9" cy="5" r="2" fill="white"/><path d="M9 7L6 13l4 8m-3-9 4-1 1 4M8 8l-4 4" stroke="white" fill="none" stroke-width="2.4"/><circle cx="4" cy="14" r="2" fill="white"/></svg>';
return icon(l==='MLB'?'baseball':'soccer',21)}
const crown=`<svg class="bigcrown" viewBox="0 0 120 92" aria-hidden="true"><defs><linearGradient id="foil" x1="0" y1="0" x2="1" y2=".75"><stop stop-color="#8b5914"/><stop offset=".32" stop-color="#fff2b0"/><stop offset=".53" stop-color="#bc7b22"/><stop offset=".78" stop-color="#ffe297"/><stop offset="1" stop-color="#976324"/></linearGradient></defs><g fill="url(#foil)" stroke="#ffe5ac" stroke-width=".65"><path d="M9 21L38 42 60 9 83 42 111 21 97 69Q60 61 23 69Z"/><path d="M24 74Q60 66 96 74L94 82Q60 75 26 82Z"/><circle cx="60" cy="9" r="5"/><circle cx="10" cy="22" r="5"/><circle cx="110" cy="22" r="5"/></g><path fill="#693700" opacity=".53" d="M11 23L38 42 24 66ZM60 11V62L38 42ZM82 42L96 68 108 26Z"/><path d="M60 28L69 45 60 56 51 45Z" fill="#fff4bd" stroke="#aa6c15" stroke-width="2"/></svg>`
