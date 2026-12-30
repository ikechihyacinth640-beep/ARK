import { initializeApp } from 'https://www.gstatic.com/firebasejs/11.10.0/firebase-app.js';
import { getAuth, GoogleAuthProvider, signInWithPopup, signOut, onAuthStateChanged, setPersistence, browserSessionPersistence } from 'https://www.gstatic.com/firebasejs/11.10.0/firebase-auth.js';
import { getFirestore, collection, addDoc, getDocs, query, orderBy, limit, serverTimestamp, Timestamp, doc, updateDoc, deleteDoc } from 'https://www.gstatic.com/firebasejs/11.10.0/firebase-firestore.js';
const $ = id => document.getElementById(id);
const tell = message => { $('message').textContent = message; };
let auth, db, user, project, selected;
let generation = 0;
const cols = name => collection(db,'users',user.uid,name);
const create = (tag,text) => { const el = document.createElement(tag); el.textContent = text; return el; };
const button = (title,fn) => { const b=create('button',title); b.className='secondary'; b.addEventListener('click',()=>perform(fn)); return b; };
async function perform(fn) { try { await fn(); } catch { tell('Action failed. Check sign-in, connection, and task status. No retry was launched.'); } }
function hideToken() { selected=undefined; $('command').hidden=true; $('token').hidden=true; $('tokeninfo').hidden=true; $('command').textContent=''; }
function choose(id) { if(!/^[A-Za-z0-9_-]{1,128}$/.test(id))throw Error('invalid job ID'); selected=id; $('command').textContent=`python3 hive.py --project ${project} --job ${id} --approve`; $('command').hidden=false; $('token').hidden=false; $('tokeninfo').hidden=false; }
async function refreshJobs() {
  const g=generation; if(!user) return;
  const snap=await getDocs(query(cols('jobs'),orderBy('createdAt','desc'),limit(20)));
  if(g!==generation)return;
  $('jobs').replaceChildren();
  if(snap.empty) $('jobs').append(create('p','No tasks yet.'));
  for(const item of snap.docs){ const v=item.data(); const card=create('article',''); card.className='card';
    card.append(create('small',`${v.status.toUpperCase()} / ${v.kind} / ${v.mode}`),create('p',v.question));
    if(v.answer) card.append(create('p',`${v.quality}: ${v.answer}`));
    if(v.status==='queued'){card.append(button('Select worker command',()=>choose(item.id)));}
    const stale=v.status==='running'&&v.leaseUntil?.toMillis()<=Date.now();
    if(v.status==='queued'||stale)card.append(button('Cancel task',async()=>{ if(confirm('Cancel this queued or expired task?')){await updateDoc(item.ref,{status:'cancelled'});hideToken();await refreshJobs();}}));
    if(v.status!=='running')card.append(button('Delete',async()=>{if(confirm('Permanently delete this task?')){await deleteDoc(item.ref);hideToken();await refreshJobs();}}));
    $('jobs').append(card);
  }
}
async function refreshNotes(){ const g=generation; if(!user)return; const snap=await getDocs(query(cols('memory'),orderBy('createdAt','desc'),limit(10)));if(g!==generation)return;$('notes').replaceChildren();for(const entry of snap.docs){const card=create('article','');card.className='card';card.append(create('p',entry.data().note),button('Delete note',async()=>{if(confirm('Delete this note?')){await deleteDoc(entry.ref);await refreshNotes();}}));$('notes').append(card);} }
try {
  const response=await fetch('/__/firebase/init.json',{cache:'no-store'}); if(!response.ok)throw Error('not configured');
  const config=await response.json(); if(!/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(config.projectId))throw Error('invalid config');
  project=config.projectId; const app=initializeApp(config); auth=getAuth(app); db=getFirestore(app);
  await setPersistence(auth,browserSessionPersistence);
  $('login').disabled=false;
  $('login').onclick=()=>perform(()=>signInWithPopup(auth,new GoogleAuthProvider()));
  $('logout').onclick=()=>perform(()=>signOut(auth));
  onAuthStateChanged(auth,async(u)=>{generation++; user=u; hideToken(); $('jobs').replaceChildren(); $('notes').replaceChildren(); $('question').value=''; $('note').value=''; $('private').hidden=!u; $('login').hidden=Boolean(u); $('logout').hidden=!u; $('identity').textContent=u?'Authenticated · private records':'Sign in to work with your private Hive ledger.'; if(u)await perform(async()=>{await refreshJobs();await refreshNotes();});});
  $('taskform').addEventListener('submit',e=>{e.preventDefault();perform(async()=>{const question=$('question').value.trim(); if(!user||!question)return; const ref=await addDoc(cols('jobs'),{kind:$('kind').value,mode:$('mode').value,question,useMemory:$('memory').checked,status:'queued',createdAt:serverTimestamp(),worker:'',leaseUntil:Timestamp.fromMillis(0),answer:'',quality:''});$('question').value='';choose(ref.id);await refreshJobs();tell('Job queued. Start the selected worker when ready.');});});
  $('noteform').addEventListener('submit',e=>{e.preventDefault();perform(async()=>{const note=$('note').value.trim();if(!user||!note)return;await addDoc(cols('memory'),{note,createdAt:serverTimestamp()});$('note').value='';await refreshNotes();tell('Private note saved.');});});
  $('refresh').onclick=()=>perform(async()=>{await refreshJobs();await refreshNotes();tell('Ledger refreshed.');});
  $('token').onclick=()=>perform(async()=>{if(!user||!selected)return; if(!confirm('Copy a temporary credential for your own trusted Codespace?'))return;await navigator.clipboard.writeText(await user.getIdToken(true));tell('Temporary token copied. Paste into the hidden worker prompt only, then clear your clipboard.');});
} catch { $('identity').textContent='Firebase is not connected. Deploy the dashboard, enable Google sign-in and publish the Firestore rules before use.'; tell('No cloud writes were attempted.'); }
