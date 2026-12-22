const live=typeof feed!=='undefined';
const $=s=>document.querySelector(s), anchor=live?feed.anchor:'2026-12-15';
const connected=typeof bridge!=='undefined',first=connected?'2020-01-01':live?feed.first:games[0].day,last=live?feed.last:games.at(-1).day;
const guest=live&&feed.guest===true;
// Keep one real link across tab changes and Streamlit refreshes. Guests keep the header link.
const officialLine=!guest && $('.vd-line');
const starKey=guest?'v4-guest-stars':live?'v4-snapshot-stars':'v4-demo-stars';
const localTeams=new Map(Object.entries(teams).map(([k,v])=>[v[0],k]));
function teamKey(name){
 if(!localTeams.has(name)){
  const key='T'+localTeams.size;
  localTeams.set(name,key);
  teams[key]=[name,'#526f9c','#edc77e',name];
 }
 return localTeams.get(name)
}
if(live)for(const g of games){
 g.a=teamKey(g.away);g.h=teamKey(g.home);
}
const names=['賽事分析','歷史戰績','數據統計','傷兵情報','會員中心'], navIcons=['board','time','chart','medical','user'];
const markets=['勝負','讓分','大小分'], result={won:'全贏',lost:'全輸',push:'走盤',half_won:'半贏',half_lost:'半輸'};
const dayAt=(d,n=0)=>new Date(Date.parse(d+'T00:00:00Z')+86400000*n).toISOString().slice(0,10);
const mm=d=>d.slice(5).replace('-','/'), week=d=>'日一二三四五六'[new Date(d).getUTCDay()];
let page=0, day=anchor, historyDay=live?anchor:dayAt(anchor,-1), month=historyDay.slice(0,7), group='全部賽事', tab=0,days=7,mode='全部',fold=false;
const saved=new Set();try{for(const id of JSON.parse(localStorage.getItem(starKey)||'[]'))if((live&&/^[a-f0-9]{24}$/.test(id))||games.some(g=>g.id===id))saved.add(id)}catch{}
const sport=g=>['NBA','MLB'].includes(g.league)?g.league:'歐洲足球';
const inGroup=g=>group==='全部賽事'||group==='我的收藏'&&saved.has(g.id)||sport(g)===group||g.league===group;
const short=id=>teams[id][3]||teams[id][0];
const label=(p,g)=>{const [side,line]=p;if(side==='draw')return '和局';let v=side==='away'?short(g.a):side==='home'?short(g.h):side==='over'?'大分':'小分';if(line==null)return v+' 勝';let n=side==='away'?-line:line;return v+' '+(n>0&&['home','away'].includes(side)?'+':'')+n};
const btn=(attr,content,cls='',a='')=>`<button ${attr} class="${cls}" ${a?'aria-label="'+a+'"':''}>${content}</button>`;
const section=(i,t,extra='')=>`<div class="line"><h2>${icon(i,20)}${t}</h2>${extra}</div>`;
if(live)day=feed.initial;
const prior=connected?bridge.previous:null;
if(prior && prior.anchor===anchor){
 ({page,day,historyDay,month,group,tab,days,fold}=prior);
}
const loaded=d=>!connected||d>=feed.first||d.slice(0,7)===feed.archive?.slice(0,7);
const requestMonth=d=>{if(!loaded(d))bridge.archive(d)};
const hasGame=d=>games.some(g=>g.day===d&&inGroup(g));
const loading='<section role="status" class="box empty">正在載入當月賽事…</section>';
const injuryRows=()=>guest?[]:live?games.filter(g=>g.day===day&&g.league==='NBA').flatMap(g=>
 g.injuries.map(([side,out,uncertain,issued,seen,split,roster])=>({
  id:side==='away'?g.a:g.h,gameId:g.id,side,out,uncertain,issued,seen,split,roster
 }))):reports;
const injuryList=(limit)=>injuryRows().slice(0,limit).map(r=>injury(r,limit?'rail':'page')).join('')||'<p class="hint">該日未取得可核對的 NBA 報告，不代表全員健康。</p>';
const filtered=()=>games.filter(inGroup);
const endDay=live?anchor:dayAt(anchor,-1),period=n=>filtered().filter(g=>g.final&&g.day>=dayAt(endDay,1-n)&&g.day<=endDay);
const grade=(g,t)=>guest?g.results[t]?.[2]:g.picks[t][3];
function summary(rows,t=tab){
 const o=rows.map(g=>grade(g,t)).filter(Boolean), w=o.filter(x=>x.endsWith('won')).length, l=o.filter(x=>x.endsWith('lost')).length;
 return {o,w,l,p:o.length-w-l,n:w+l,rate:w+l?100*w/(w+l):null}
}
const pct=v=>v==null?'—':v.toFixed(1)+'%';
const switcher=(a,options,active)=>`<div class="switch">${options.map((n,i)=>btn('data-'+a+'="'+i+'"',n,i===active?'on':'')).join('')}</div>`;
function sidebar(){
 const all=games.filter(g=>page===1?g.day===historyDay&&g.final:g.day===day);
 const option=(k,i,n,cls='')=>btn('data-group="'+k+'"',icon(i,20)+(k==='歐洲足球'?'歐洲足球':k)+'<span class="count">'+n+'</span>',cls+(k===group?' selected':''));
 const stats=summary(filtered().filter(g=>g.final&&grade(g,tab)).slice(-10));
 return `<aside class="left"><section class="box filters">${section('list','賽事分類')}
 ${option('全部賽事','board',all.length)}${option('我的收藏','star',all.filter(g=>saved.has(g.id)).length)}
 <hr>${option('NBA','ball',all.filter(g=>g.league==='NBA').length,'basket')}${option('MLB','baseball',all.filter(g=>g.league==='MLB').length,'base')}
 <div class="socrow">${option('歐洲足球','soccer',all.filter(g=>sport(g)==='歐洲足球').length,'soc')}${btn('data-fold',icon('down',16),fold?'flip':'','收合或展開足球聯賽')}</div>
 <div class="subs ${fold?'closed':''}">${['英超','西甲','德甲','義甲','法甲','歐冠'].map((l,i)=>btn('data-group="'+l+'"','<i class="flag f'+i+'"></i>'+l+'<span>'+all.filter(g=>g.league===l).length+'</span>',group===l?'selected':'')).join('')}</div></section>
 <section class="box recent">${section('cup','近期戰績')}<div class="hint">近 10 筆已結算 · ${markets[tab]}</div>
 <div class="scoreline"><b>${stats.w}</b> 勝 <b>${stats.l}</b> 敗 <b>${stats.p}</b> 走</div>
 <div class="dots">${stats.o.map(k=>'<b title="'+result[k]+'" class="'+k+'">'+({won:'勝',lost:'敗',push:'走',half_won:'半贏',half_lost:'半輸'})[k]+'</b>').join('')||'尚無紀錄'}</div>
 ${btn('data-page="1"','查看歷史戰績','more')}</section>
 ${!officialLine?.dataset?.handle?'':`<section class="box member-line">${section('chat','官方 LINE')}
 <div class="line-id"></div>
 <div class="line-services">
  <h3>會員服務</h3>
  <ul>
   <li>${icon('crown',22)}會員開通</li>
   <li>${icon('calendar',22)}會籍續期</li>
   <li>${icon('user',22)}登入協助</li>
  </ul>
 </div></section>`}</aside>`
}
function graph(n,t=tab){
 const vals=Array.from({length:n},(_,i)=>{let d=dayAt(endDay,i-n+1);return [mm(d),summary(filtered().filter(g=>g.day===d),t).rate]});
 const width=n===7?280:600;
 let points=vals.map(([d,v],i)=>v===null?null:[6+i*(width-12)/(n-1),85-v*.75,d,v]);
 if(!points.some(Boolean))return '<p class="hint">這段期間沒有可統計的資料</p>';
 let path=points.map((p,i)=>p?(points[i-1]?'L':'M')+p.slice(0,2).join(' '):'').join(' ');
 return `<svg viewBox="0 0 ${width} 96" class="graph" role="img" aria-label="各日命中率趨勢"><defs><linearGradient id="area${n}-${page}" x2="0" y2="1"><stop stop-color="#efc475" stop-opacity=".31"/><stop offset="1" stop-color="#efc475" stop-opacity="0"/></linearGradient></defs>
 ${[10,48,85].map(y=>'<path d="M0 '+y+'H'+width+'" stroke="#30353f" stroke-dasharray="4 4"/>').join('')}
 ${points.every(Boolean)?`<path d="${path} V93 H6 Z" fill="url(#area${n}-${page})"/>`:''}<path d="${path}" fill="none" stroke="#eec374" stroke-width="2.4" stroke-linejoin="round"/>
 ${points.filter(Boolean).map(([x,y,d,v])=>`<circle cx="${x}" cy="${y}" r="3.6" stroke="#f1c675" stroke-width="2" fill="#1b2028"><title>${d}　${pct(v)}</title></circle>`).join('')}</svg>
 <div class="axis">${vals.filter((v,i)=>n===7?i%2===0:i%6===0||i===n-1).map(x=>'<span>'+x[0]+'</span>').join('')}</div>`
}
const reports=[['GSW','後衛','出賽成疑','腳踝不適'],['LAL','前鋒','確定缺陣','膝部不適'],['BOS','中鋒','賽前決定','小腿緊繃'],['NYK','後衛','確定缺陣','手腕不適']];
const rosterOpen=new Map(prior?.rosters||[]);
function rosterPanel(status,label,people,active){
 const players=people.map(p=>{
  const role=p.minutes>=30?'主力':p.minutes>=15?'固定輪換':'短時間輪換';
  const usage=p.games?`<b>${role}</b>近 ${p.games} 次出賽 · 場均 ${p.minutes.toFixed(1)} 分鐘`:'輪換樣本不足';
  return `<li><div><strong>${p.zh||p.name}</strong>${p.zh?'<span>'+p.name+'</span>':''}</div>
    <div class="vd-cause">${p.reason||'原因未收錄'}</div><small>${usage}</small></li>`;
 }).join('');
 return `<section class="vd-roster" data-list="${status}" ${active?'':'hidden'}>
   <h4>${label} · ${people.length} 人</h4><ul>${players}</ul>
   <small>賽前名單 · 非即時更新</small></section>`;
}
function injury(row,context='card'){
 if(!live){
  const [id,role,status,reason]=row;
  return `<div class="inj">${badge(id,35)}<div><strong>${short(id)} · ${role}</strong><small>${reason}</small></div><em class="${status==='確定缺陣'?'lost':'push'}">${status}</em></div>`;
 }
 const {id,out,uncertain,issued,seen,split,roster}=row;
 const key=context+':'+row.gameId+':'+row.side;
 let panels='';
 const cell=(kind,label,count,status)=>{
  const people=roster?.[status];
  if(!count||people?.length!==count)return `<div class="availability-${kind}"><dt>${label}</dt><dd>${count} 人</dd></div>`;
  const active=rosterOpen.get(key)===status;
  panels+=rosterPanel(status,label,people,active);
  return `<div class="availability-${kind}"><dt>${label}</dt><dd>${count} 人
   <button type="button" data-roster="${status}" data-roster-key="${key}" aria-expanded="${active}"
    aria-label="${short(id)} · ${label} ${count} 人名單">${icon('down',14)}</button></dd></div>`;
 };
 const absent=cell('out','確定缺陣',out,'Out');
 const detail=split
  ? cell('unlikely','大概率缺陣',split.Doubtful,'Doubtful')+cell('question','出賽存疑',split.Questionable,'Questionable')+cell('likely','大概率出賽',split.Probable,'Probable')
  : cell('other','另有出賽未定',uncertain);
 return `<div class="availability">
  <div class="availability-team">${badge(id,32)}<strong>${short(id)}</strong></div>
  <dl>${absent}${detail}</dl>${panels}
  ${panels?'<small class="vd-help">點選人數查看球員名單</small>':split&&out+uncertain?'<small class="vd-help">此快照無可核對的球員明細</small>':''}
  ${split?'':'<small>此快照僅有可核對的合計，無法細分。</small>'}
  <small>發布 ${issued} · 取得 ${seen}</small></div>`;
}
function member(){if(live)return `<section class="vip">${crown}<div class="vipname">${icon('crown',20)} ${feed.expires?'VIP 會員':'管理員預覽'}</div><div class="expiry">${feed.expires?'有效至 '+feed.expires:'會員唯讀介面'}</div><div class="vline">台灣時間 ${btn('data-page="4"','會員中心')}</div></section>`;return `<section class="vip">${crown}<div class="vipname">${icon('crown',20)} VIP 會員</div><small>會員編號　DL-0001</small><div class="expiry">剩餘 <b>7</b> 天</div><div class="vline"><span>有效至 2026/12/21</span>${btn('data-page="4"','會員中心')}</div></section>`}
function rightbar(){
 const st=summary(period(7));
 const intro=guest?`<section class="vip">${crown}<div class="vipname">${icon('user',20)} 訪客瀏覽</div><div class="expiry">賽程與歷史戰績</div><div class="vline">查看賽前預測 ${btn('data-login','會員登入')}</div></section>`:member();
 return `<aside class="right">${intro}<section class="box trend">${section('trend','近 7 日命中率')}${switcher('market',markets,tab)}
 <div class="bigstat">${pct(st.rate)}<small>${st.w} 勝 ${st.l} 敗 ${st.p} 走</small></div>${graph(7)}<div class="hint">${group} · 有效樣本 ${st.n} 筆</div>${btn('data-page="2"','查看數據統計','more')}</section>
 ${guest?'':`<section class="box injuries">${section('medical','傷兵情報',live?'<small>'+mm(day)+'</small>':'<small>示範</small>')}${injuryList(3)}${btn('data-page="3"','完整傷兵情報','more')}</section>`}</aside>`
}
function guestBody(g,team,a,h){
 const center=g.final?`<small>最終比分</small><div>${g.final[0]} <span>:</span> ${g.final[1]}</div>`
  :`<small>台灣時間</small><div class="guest-time">${g.t}</div>`;
 const arena=`<div class="arena">${team(g.a,a,'客')}<div class="numbers">${center}</div>${team(g.h,h,'主')}</div>`;
 if(!g.final)return arena+(g.status?'<div class="grade-note">延期或取消，不列入戰績</div>':
  btn('data-login',icon('user',16)+' 會員登入查看賽前預測','guest-cta'));
 if(!g.results.some(Boolean))return arena+'<div class="grade-note">僅顯示終場比分，不列入戰績</div>';
 return arena+'<div class="picks graded">'+g.results.map((r,i)=>`<div class="pick ${r?.[2]||''}"><small>${markets[i]}</small><strong>${r?label(r,g):'—'}</strong><em>${r?result[r[2]]:'不計入'}</em></div>`).join('')+'</div>';
}
function card(g){
 const [a,h]=[teams[g.a],teams[g.h]],soc=sport(g)==='歐洲足球', scores=g.final||(soc?g.correct:g.league==='NBA'?g.score?.map(Math.round):g.score),fav=saved.has(g.id);
 const team=(id,t,role)=>`<div class="team">${badge(id)}<h3>${t[0]}</h3><small>${role}隊</small></div>`;
 const head=`<article class="game" style="--a:${a[1]};--h:${h[1]}"><div class="gamehead">${leagueIcon(g.league)}<b>${g.league}</b><i></i>${icon('clock',16)} ${mm(g.day)}　${g.t}<span class="status ${g.final?'done':g.started||g.status?'pending':''}">${g.final?'已完賽':g.status?'延期／取消':g.started?'待確認賽果':'未開賽'}</span>${btn('data-star="'+g.id+'" aria-pressed="'+fav+'"',icon('star',22,fav),fav?'fav':'',fav?'取消收藏':'收藏賽事')}</div>`;
 if(guest)return head+guestBody(g,team,a,h)+'</article>';
 return head+`
 <div class="arena">${team(g.a,a,'客')}<div class="numbers"><small>${g.final?'最終比分':'預估比分'}</small><div>${scores?.[0]??'—'} <span>:</span> ${scores?.[1]??'—'}</div><small>${g.final?((soc?g.correct:g.score)?'賽前預估 '+(soc?g.correct:g.score).join(' : '):'無賽前預測'):!scores?(g.late?'開賽後收錄':!g.started?'已收錄，等候模型':'無賽前預測'):soc?'比分機率 '+pct(g.chance):'模型預測'}</small></div>${team(g.h,h,'主')}</div>
 ${g.odds?'<div class="chance">'+(`<div class="legend"><b>${g.odds[0].toFixed(1)}%</b>${soc?'和局 '+g.odds[1].toFixed(1)+'%':'勝率預估'}<b>${g.odds[2].toFixed(1)}%</b></div><div class="linebar">${g.odds.map(x=>'<i style="flex:'+x+'"></i>').join('')}</div>`)+'</div>':''}
 ${g.picks.some(p=>p[2]!=null)?'<div class="picks">'+g.picks.map((p,i)=>p[2]===null?'<div class="pick"><small>'+markets[i]+'</small><strong>—</strong></div>':`<div class="pick ${p[3]||''}"><small>${['勝率最高','讓分過盤率','大小過盤率'][i]}</small><strong>${label(p,g)}</strong><b>${p[2].toFixed(1)}<small>%</small></b>${p[3]?'<em>'+result[p[3]]+'</em>':p[4]==='model_reference'?'<em class="ref">參考線</em>':g.final?'<em>不計績效</em>':''}</div>`).join('')+'</div>':'<div class="grade-note">'+(g.late?'首次收錄時已開賽，僅顯示賽果':g.started?'未保存賽前模型，不計入戰績':'等待賽前資料')+'</div>'}
 <details><summary>賽事詳情 ${icon('down',16)}</summary><div class="inside"><p>預估${soc?'進球':'得分'}（客／主）　${g.score?.join(' ／ ')||'資料不足'}</p>
 ${g.pitchers?.length?'<p>預定先發投手（客／主）　'+g.pitchers.join(' ／ ')+'</p>':''}
 ${soc&&g.correct?'<p>賽前比分預測　'+g.correct.join(' : ')+' · '+pct(g.chance)+(g.final&&g.verified?(g.correct.join(':')===g.final.join(':')?' · 比分命中':' · 比分未中'):'')+'</p>':''}
 ${g.public_final?'<p>已自動核對公開賽果</p>':''}<p>收錄時間　${live?g.captured||'時間未知':mm(dayAt(g.day,-1))+' 12:00'}（台灣）</p><p>${live?(!g.verified?'缺賽前時間證據，不計入戰績。':g.manual?'人工校正盤。':'保存的賽前預測。')+'參考線不列入戰績。':g.picks[1][4]==='model_reference'?'只有模型參考線，不列入讓分及大小分戰績。':'示範盤口，依賽前版本計算。'}${soc?'正規 90 分鐘含補時，不含延長及 PK。':''}</p>
 ${injuryRows().filter(r=>live?r.gameId===g.id:[g.a,g.h].includes(r[0])&&!g.final&&g.day===anchor).map(r=>injury(r)).join('')}<p>${live?'模型估計，未完成樣本外驗證':'示範資料'} · 傷停不調整機率 · PASS</p></div></details></article>`
}
function dateStrip(){
 const from=dayAt(day,-3);
 return `<div class="dates">${btn('data-shift="-1"',icon('left'),'','前一天')}${Array.from({length:7},(_,i)=>{let d=dayAt(from,i);return btn('data-day="'+d+'" '+(d<first||d>last?'disabled':''),'<span>'+(d===anchor?(live?'今日':'示範日'):'週'+week(d))+'</span><b>'+mm(d)+'</b>',(hasGame(d)?'has-game ':'')+(d===day?'active ':'')+(i<1||i>5?'outside':''))}).join('')}${btn('data-shift="1"',icon('right'),'','後一天')}</div>`
}
function listing(){
 const rows=filtered().filter(g=>g.day===day);
 return `<div class="line title"><h1>賽事分析</h1>${btn('data-calendar',icon('calendar',17)+day.slice(0,4)+' 年 '+day.slice(5,7)+' 月','calendar')}</div>${dateStrip()}
 <div class="mobilecat">${['全部賽事','NBA','MLB','歐洲足球','我的收藏'].map(x=>btn('data-group="'+x+'"',x==='我的收藏'?icon('star',18):x,group===x?'selected':'',x)).join('')}</div>
 ${['NBA','MLB','全部賽事','我的收藏'].includes(group)?'':`<div class="mobilecat football">${['英超','西甲','德甲','義甲','法甲','歐冠'].map(x=>btn('data-group="'+x+'"',x,group===x?'selected':'')).join('')}</div>`}
 <div class="line meta"><span>${group}　·　${rows.length} 場</span><small>${rows.filter(g=>g.final).length} 場完賽　·　台灣時間</small></div>
 ${!loaded(day)?loading:rows.map(card).join('')||empty()}`
}
const empty=()=>`<section class="box empty">${icon('calendar',36)}<h3>${group==='我的收藏'?'這天還沒有收藏':live?'尚無符合的快照，不代表沒有比賽':'此篩選沒有示範賽事'}</h3>${btn('data-reset','查看全部賽事','more')}</section>`;
function calendar(history=false){
 const m=month+'-01', end=new Date(Date.UTC(+m.slice(0,4),+m.slice(5,7),0)).getUTCDate(),start=new Date(m).getUTCDay();
 return `<section class="box cal"><div class="line">${btn('data-month="-1"',icon('left'),'','上個月')}<h2>${month.replace('-',' 年 ')} 月</h2>${btn('data-month="1"',icon('right'),'','下個月')}</div><div class="grid">${[...'日一二三四五六'].map(s=>'<span>'+s+'</span>').join('')}${'<i></i>'.repeat(start)}${Array.from({length:end},(_,i)=>{
 const d=dayAt(m,i), st=summary(filtered().filter(g=>g.day===d)), off=d<first||d>(history?endDay:last);
 return btn((off?'disabled ':'')+(history?'data-history':'data-day')+'="'+d+'"',String(i+1)+(history&&!off&&loaded(d)&&st.o.length?'<small>'+st.w+'勝'+st.l+'敗</small>':''),d===(history?historyDay:day)?'active':hasGame(d)?'has-game':'')
 }).join('')}</div></section>`
}
function historyView(){
 const monthRows=filtered().filter(g=>g.final&&g.day.startsWith(month));
 const rows=monthRows.filter(g=>g.day===historyDay);
 const rollup=(list,prefix)=>{
  const s=summary(list);
  return `<div class="line tally"><span>${prefix} · ${markets[tab]}</span><b>${s.w} 勝　${s.l} 敗　${s.p} 走</b></div>`;
 };
 const ready=loaded(month+'-01');
 const heading=`<div class="line title"><h1>歷史戰績</h1>${switcher('market',markets,tab)}</div>${groupChoice()}${calendar(true)}`;
 if(!ready)return heading+loading;
 const totals=`<section class="box history-totals">${rollup(monthRows,month.slice(5)+' 月合計')}${rollup(rows,mm(historyDay))}<small>半贏列勝、半輸列敗，走盤另計。只統計已核對且符合計算條件的結果。</small></section>`;
 return heading+totals+(rows.map(card).join('')||'<section class="box empty">當日尚無符合條件的完賽紀錄</section>');
}
function groupChoice(){return `<select aria-label="運動分類" id="scope">${['全部賽事','NBA','MLB','歐洲足球','英超','西甲','德甲','法甲','義甲','歐冠','我的收藏'].map(x=>'<option '+(x===group?'selected':'')+'>'+x+'</option>').join('')}</select>`}
function statsPage(){
 const st=summary(period(days));
 return `<div class="line title"><h1>數據統計</h1>${switcher('range',['近 7 日','近 30 日'],days===7?0:1)}</div>${groupChoice()}<section class="box analytics">${switcher('market',markets,tab)}<div class="bigstat">${pct(st.rate)}<small>${st.w} 勝 ${st.l} 敗 ${st.p} 走</small></div>${graph(days)}
 <p>近 ${days} 日 · ${mm(dayAt(endDay,1-days))} 至 ${mm(endDay)} · ${live?'已結算快照':'示範數據'}</p>
 ${markets.map((x,i)=>{let s=summary(period(days),i);return `<div class="statrow"><b>${x}</b><small>${s.w} 勝 ${s.l} 敗 ${s.p} 走 · 樣本 ${s.n}</small><strong>${pct(s.rate)}</strong></div>`}).join('')}
 <p>命中率為（全贏＋半贏）÷（全贏＋半贏＋全輸＋半輸）。不含走盤、未完賽、未取得實盤的參考線。不同市場分開統計。</p>
 ${Object.entries(result).map(([k,v])=>v+' '+st.o.filter(o=>o===k).length).join(' · ')}</section>`
}
function infoPage(){if(live)return `<h1>傷兵情報</h1><section class="box info">${section('medical','NBA · '+mm(day))}<p>每位球員只計入一類。只有「確定缺陣」代表已確認不出賽。</p><p>點選人數查看賽前名單。依同隊近 5–10 次出賽的場均時間分類：主力 ≥30 分鐘、固定輪換 15 至未滿 30 分鐘、短時間輪換低於 15 分鐘。非官方先發。時間均為台灣時間，請從賽事分析切換比賽日。</p>${injuryList()}<p>未列出不代表全員健康，傷停未調整預測機率。</p></section>`;return `<h1>傷兵情報</h1><section class="box info">${section('medical','NBA · 12/15 示範')}<p>僅展示出勤狀態的版面，並非球員實際傷情，未用於機率調整。</p>${reports.map(injury).join('')}<p>未列出的球隊沒有示範報告，不代表全員健康。</p></section>`}
function profile(){return `<h1>會員中心</h1>${member()}${connected&&feed.member?btn('data-logout','登出','logout'):''}<section class="box info">${section('star','我的收藏')}<p>只儲存在本瀏覽器。點選賽事可回到該場比賽。</p>${games.filter(g=>saved.has(g.id)).map(g=>btn('data-jump="'+g.id+'"',mm(g.day)+'　'+short(g.a)+' vs '+short(g.h),'jump')).join('')||'尚未收藏賽事'}</section><section class="box info">${section('alert','關於此版本')}<p>${live?'會員專區 · 快照以人工發布版優先。已結算的模型戰績不代表未來表現。':'V4.0 私人預覽，所有賽程、傷病與會員資料均為示範，未連接正式帳號。'}日期按台灣實際開賽日顯示，對應前一日建立的快照。</p></section>`}
function render(){
 $('#nav').innerHTML=(guest?names.slice(0,3):names).map((n,i)=>btn('data-page="'+i+'"',icon(navIcons[i],19)+'<span>'+n+'</span>',(page===i?'current ':'')+(guest?'guest-tab':''))).join('');
 $('#user').innerHTML=(live?'<span class="demo">V4.0</span>':'<a class="demo" style="color:#ffda85;font-size:.88rem;text-decoration:none" href="check.html">排程驗收</a>')+btn('data-notice',icon('bell',21),'bell','查看公告')+btn('data-page="4"','<b>V</b>'+icon('down',16),'avatar','會員中心');
 if(guest)$('#user').innerHTML='<span class="demo">訪客</span>'+btn('data-login','會員登入','guest-login');
 $('#app').innerHTML=sidebar()+'<main>'+[listing,historyView,statsPage,infoPage,profile][page]()+'</main>'+(page===4?'<aside class="right"></aside>':rightbar());
 if(officialLine?.dataset?.handle){
  const handle=officialLine.dataset.handle;
  $('.line-id').textContent=handle;
  officialLine.textContent='加入 LINE 好友';
  officialLine.setAttribute('aria-label','加入官方 LINE 好友 '+handle+'（另開視窗）');
  $('.member-line').append(officialLine);
 }
 if(page===2)document.querySelector('.right .trend')?.remove();
 if(!live)document.querySelector('main').insertAdjacentHTML('afterbegin','<div class="hint" style="margin-bottom:12px;color:#efc77c">V4.0 示範資料 · 非即時賽事或真實績效</div>');
 document.querySelectorAll('article.game').forEach(el=>el.id=el.querySelector('[data-star]').dataset.star);
}
const modal=$('#modal');
function show(html){modal.innerHTML=btn('data-close',icon('cross'), 'close','關閉')+html;if(!modal.open)modal.showModal()}
let timer;
function tip(t){$('#toast').textContent=t;$('#toast').classList.add('show');clearTimeout(timer);timer=setTimeout(()=>$('#toast').classList.remove('show'),1800)}
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;const d=b.dataset;
 if('roster'in d&&!guest){
  const box=b.closest('.availability'), expand=b.getAttribute('aria-expanded')!=='true';
  if(expand)rosterOpen.set(d.rosterKey,d.roster);else rosterOpen.delete(d.rosterKey);
  box.querySelectorAll('[data-roster]').forEach(el=>el.setAttribute('aria-expanded',String(expand&&el===b)));
  box.querySelectorAll('[data-list]').forEach(el=>el.hidden=!expand||el.dataset.list!==d.roster);
  return;
 }
 let top=false,target='';
 if('login'in d&&guest&&connected)return bridge.login();
 if(guest&&'page'in d&&!['0','1','2'].includes(d.page))return;
 if('logout'in d&&connected&&feed.member)return bridge.logout();
 if('close'in d){modal.close();return}
 if('notice'in d)return show(live?'<h2>會員公告</h2><p>每日台灣時間中午 12:00 排程更新隔日賽事，部分賽程可能提前收錄。日期列以實際比賽日為準，請以快照時間為準。模型未完成樣本外驗證，所有訊號維持 PASS。</p>':'<h2>會員公告</h2><p>本次開放 V4.0 版面預覽，示範日為 2026/12/15，跨季賽事僅供操作測試。</p><p>日期列顯示比賽日。正式版預計每天台灣中午 12:00 開始更新隔日賽事，實際以快照建立時間為準。</p>');
 if('calendar'in d){month=day.slice(0,7);requestMonth(month+'-01');return show(calendar())}
 if('month'in d){let m=dayAt(month+'-01',+d.month===1?32:-1).slice(0,7);if(m<first.slice(0,7)||m>(page===1?endDay:last).slice(0,7))return;month=m;if(modal.open){show(calendar());requestMonth(m+'-01');return}historyDay=m===endDay.slice(0,7)?endDay:m+'-01';requestMonth(m+'-01');}
 if('page'in d){page=+d.page;month=historyDay.slice(0,7);top=true}
 if('shift'in d){const next=dayAt(day,+d.shift);if(next<first||next>last)return tip('已到可查詢日期範圍邊界');day=next}
 if('day'in d){day=d.day;modal.close()}
 if('history'in d)historyDay=d.history;
 if('group'in d){group=d.group;if(page>2)page=0}
 if('fold'in d)fold=!fold;
 if('reset'in d){group='全部賽事';if(page===0)day=live?feed.initial:anchor}
 if('market'in d)tab=+d.market;
 if('range'in d)days=+d.range===0?7:30;
 if('star'in d){const id=d.star;if(saved.has(id))saved.delete(id);else saved.add(id);try{localStorage.setItem(starKey,JSON.stringify([...saved]));tip(saved.has(id)?'已加入收藏':'已移除收藏')}catch{tip('收藏僅保留至關閉此頁')}}
 if('jump'in d){page=0;group='全部賽事';day=games.find(g=>g.id===d.jump).day;target=d.jump}
 if(!('month'in d)&&(page===0||page===1))requestMonth(page===0?day:month+'-01');
 const opened=[...document.querySelectorAll('article details[open]')].map(x=>x.closest('article').id);
 render();for(const id of opened){const det=document.getElementById(id)?.querySelector('details');if(det)det.open=true}
 if(top)connected?bridge.top():window.scrollTo(0,0);if(target)document.getElementById(target)?.scrollIntoView({block:'center'})
});
document.addEventListener('change',e=>{if(e.target.id==='scope'){group=e.target.value;render()}});
render();
if(prior){
 for(const id of prior.open){const item=document.getElementById(id)?.querySelector('details');if(item)item.open=true}
 if(modal.open)show(calendar());
}
