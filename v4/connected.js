// Only the archive date and navigation actions travel back to the server.
export default function dashboard(component) {
 const root=component.parentElement.querySelector('.vd-connected');
 const signature=JSON.stringify(component.data);
 if(root.signature===signature && root.querySelector('main'))return;
 const previous=root.readView?.();
 root.listeners?.abort();
 const listeners=root.listeners=new AbortController();
 const document={
   querySelector:sel=>root.querySelector(sel),
   querySelectorAll:sel=>root.querySelectorAll(sel),
   getElementById:id=>root.querySelector('article[id="'+id+'"]'),
   addEventListener:(type,fn)=>root.addEventListener(type,fn,{signal:listeners.signal})
 };
 const feed=component.data,games=feed.games.map(g=>({...g}));
 const bridge={
   previous,
   archive:d=>component.setStateValue('archive',d),
   login:()=>component.setTriggerValue('login',true),
   logout:()=>component.setTriggerValue('logout',true),
   top:()=>root.scrollIntoView({block:'start'})
 };
 /* ART */
 /* APP */
 root.readView=()=>({day,historyDay,month,page,group,tab,days,mode,fold,anchor,archive:feed.archive,
    rosters:[...rosterOpen],
    open:[...root.querySelectorAll('article details[open]')].map(x=>x.closest('article').id)});
 root.signature=signature;
}
