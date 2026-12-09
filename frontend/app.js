const chatStyles = {
  simple: 'Simple & clear',
  detailed: 'Detailed',
  'exam-oriented': 'Exam-oriented',
};
const chatStyleKey = 'notesera.chat.style';
function savedChatStyle() {
  try {
    const style = localStorage.getItem(chatStyleKey);
    if (Object.hasOwn(chatStyles, style)) return style;
  } catch {
    // Storage can be unavailable in some browsers.
  }
  return 'simple';
}

const state={chatStyle:savedChatStyle(),docs:[],selected:new Set(),messages:[],chatPending:false,quiz:null,answers:{},feedback:null,paper:null,attempts:[],topics:[],weak:[],provider:null};
const $=s=>document.querySelector(s), view=$('#view'), notice=$('#notice');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const GATEWAY=[502,503,504];
// Render's free plan sleeps when idle: wait for /health, then let the caller retry once.
const wake=async()=>{flash('Waking up the server (free hosting) - this can take up to a minute...',true);for(let i=0;i<30;i++){try{if((await fetch('/health',{cache:'no-store'})).ok){clear();return true}}catch{}await new Promise(r=>setTimeout(r,3000))}return false};
const fetchRetry=async(path,opts)=>{for(let attempt=0;;attempt++){let r;try{r=await fetch(path,opts)}catch{if(attempt||!await wake())throw Error('Could not reach the server. Please try again in a minute.');continue}
  if(GATEWAY.includes(r.status)&&!(r.headers.get('content-type')||'').includes('json')){if(attempt||!await wake())throw Error('The server is still starting up (HTTP '+r.status+'). Please try again in a minute.');continue}return r}};
const api=async(path,opts={})=>{let r=await fetchRetry(path,opts);let data;try{data=await r.json()}catch{throw Error('The server returned an unreadable response (HTTP '+r.status+').')}if(!r.ok){let m=data.error?.message||'Request failed';if(r.status===429)m='Too many requests right now - please wait a few seconds and try again. '+(data.error?.code==='app_rate_limit'?'':'('+m+')');throw Error(m+(data.error?.details?.length?': '+data.error.details.map(x=>x.message).join('; '):''))}return data};
const post=(path,data)=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
const flash=(msg,ok=false)=>{notice.innerHTML=`<div class="${ok?'notice':'error'}" role="${ok?'status':'alert'}">${esc(msg)}</div>`};
const clear=()=>notice.innerHTML='';
// ChatGPT-style rendering: Markdown + LaTeX maths (falls back to plain text if the CDN libraries are unavailable).
const mdi=t=>md(t).replace(/^\s*<p>([\s\S]*)<\/p>\s*$/,'$1');
function md(text){
  text=String(text??'');
  if(!window.marked||!window.DOMPurify)return esc(text).replace(/\n/g,'<br>');
  const math=[];
  text=text.split(/(```[\s\S]*?```|`[^`\n]*`)/).map((part,i)=>i%2?part:part.replace(/\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$\w])\$(?![\s$])([^\n$]+?)(?<![\s\\])\$(?![\d$])/g,(m,a,b,c,d)=>{math.push({tex:(a??b??c??d).trim(),display:a!==undefined||b!==undefined});return 'MATHPH'+(math.length-1)+'ENDPH'})).join('');
  let html=DOMPurify.sanitize(marked.parse(text,{gfm:true,breaks:true}));
  return html.replace(/MATHPH(\d+)ENDPH/g,(m,i)=>{const x=math[+i];if(!x)return m;try{return window.katex?katex.renderToString(x.tex,{displayMode:x.display,throwOnError:false}):esc((x.display?'$$':'$')+x.tex+(x.display?'$$':'$'))}catch{return esc(x.tex)}});
}
const win=(title,content,color='')=>`<section class="window"><div class="window-head ${color}"><span>${title}</span><span class="dots" aria-hidden="true">□ ▫ ×</span></div><div class="window-body">${content}</div></section>`;
const empty=(icon,title,text)=>`<div class="empty"><div class="empty-icon">${icon}</div><strong>${title}</strong>${text}</div>`;
const sources=items=>items?.length?`<div class="sources"><details><summary>✧ View ${items.length} source${items.length===1?'':'s'}</summary>${items.map(s=>`<div class="source"><strong>${esc(s.filename)} · page ${esc(s.page)}</strong><br>${esc(s.excerpt)}</div>`).join('')}</details></div>`:'';
const materialStatus = () => state.selected.size ? `${state.selected.size} selected` : 'No selection means all documents.';
const materialSummary = () => state.selected.size ? `${state.selected.size} selected` : 'All documents';
const selections=()=>`<div class="select-list">${state.docs.length?state.docs.map(d=>`<label><input type="checkbox" data-doc="${esc(d.id)}" ${state.selected.has(d.id)?'checked':''}> ${esc(d.filename)}</label>`).join(''):'<span class="hint">No documents yet. Upload a PDF to get started.</span>'}</div><p class="hint" data-material-status>${materialStatus()}</p>`;
function materialPicker() {
  return `<details class="material-picker">
    <summary>Study material <span data-material-summary>${materialSummary()}</span></summary>
    <div class="material-options">${selections()}</div>
  </details>`;
}
const selector=()=>win('▤ &nbsp; SELECT MATERIAL',`<p class="hint">Choose which notes to use for this session.</p>${selections()}<a class="btn light small" href="#documents">+ Manage documents</a>`,'pink');
const ids=()=>state.selected.size?[...state.selected]:null;
const metadata={dashboard:['Welcome back, learner','A little space to make big things happen.'],documents:['Your study materials','All your notes, together in one little place.'],chat:['Chat with your notes','Ask away. Your study materials are here to help.'],practice:['Time to practise','Small steps, big progress. You’ve got this!'],paper:['Make a question paper','Turn your notes into a little exam practice.'],results:['Your progress','Take a look at how far you’ve come.']};
async function refreshDocs(){state.docs=(await api('/documents')).documents;let valid=new Set(state.docs.map(d=>d.id));state.selected=new Set([...state.selected].filter(id=>valid.has(id)))}
async function refreshResults(){let [a,t]=await Promise.all([api('/attempts'),api('/topics/performance')]);state.attempts=a.attempts;state.topics=t.topics}
function dashboard(){const quick=[['▤','My documents','Upload and organise your study notes.','documents'],['▧','Chat with notes','Ask questions, find answers.','chat'],['✎','MCQ practice','Put your knowledge to the test.','practice'],['▥','Question paper','Prepare for your next exam.','paper']];return `${win('✦ &nbsp; A LITTLE NOTE FOR YOU',`<div class="hero"><div class="hero-copy"><div class="kicker">YOUR LEARNING JOURNEY STARTS HERE</div><h2>Let’s make studying<br>a little more magical. <span style="color:#d68bb5">✦</span></h2><p>Upload your notes, ask questions, and practise at your own pace. Your next bright idea is waiting.</p><a class="btn" href="#documents">Add your notes &nbsp; →</a></div><div class="hero-art"><span class="art-spark">✦</span><div class="art-window"><div class="art-top">◦ ◦ ◦</div><div class="art-content">📚 <span style="color:#d59ac4">✧</span><div class="kicker">YOU’VE GOT THIS!</div></div></div></div></div>`)}<div class="section-title"><div><h2>What would you like to do?</h2><p>Pick a place to start your study session.</p></div><span class="kicker">YOUR STUDY TOOLKIT ✧</span></div><div class="card-grid">${quick.map(([i,t,d,p])=>`<a class="quick-card" href="#${p}"><div class="icon">${i}</div><h3>${t} &nbsp; ↗</h3><p>${d}</p></a>`).join('')}</div><div class="dash-bottom">${win('▤ &nbsp; RECENT DOCUMENTS',state.docs.length?`<div class="doc-list">${state.docs.slice(0,3).map(d=>`<div class="doc-item"><div class="doc-meta"><div class="doc-icon">▤</div><div><strong>${esc(d.filename)}</strong><div class="hint">${d.pages} pages</div></div></div><span class="tag">${esc(d.status)}</span></div>`).join('')}</div>`:empty('▤','A clean slate!','Upload your first PDF and let the learning begin.'),'blue')}${win('♡ &nbsp; YOUR PROGRESS',state.attempts.length?`<p><strong>${state.attempts.length}</strong> quiz attempt${state.attempts.length===1?'':'s'} so far.</p><a href="#results" class="btn light small">See results →</a>`:empty('✧','Every journey starts somewhere','Complete a quiz to see your progress here.'),'pink')}</div>`}
function documents(){return `<div class="stack workspace">${win('▤ &nbsp; YOUR DOCUMENTS',state.docs.length?`<div class="doc-list">${state.docs.map(d=>`<div class="doc-item"><div class="doc-meta"><div class="doc-icon">▤</div><div><strong>${esc(d.filename)}</strong><div class="hint">${d.pages} pages · ${esc(d.status)}</div></div></div><button class="btn light small" data-delete="${esc(d.id)}">Delete</button></div>`).join('')}</div>`:empty('▤','No documents yet','Your PDFs will feel right at home here.'),'blue')}${win('✦ &nbsp; ADD YOUR NOTES',`<p class="hint">Text-based PDFs work best. Scanned pages may need OCR.</p><form id="upload-form"><div class="field"><label for="files">Choose PDF files</label><input id="files" type="file" accept=".pdf,application/pdf" multiple required></div><button class="btn pink" type="submit">↑ &nbsp; Upload PDFs</button></form><div id="upload-results" aria-live="polite"></div>`,'pink')}${materialPicker()}</div>`}
function chat() {
  const options = Object.entries(chatStyles).map(([style, label]) =>
    `<option value="${style}"${state.chatStyle === style ? ' selected' : ''}>${esc(label)}</option>`
  ).join('');
  const messages = state.messages.map((message, index) => `
    <div class="bubble ${message.role === 'user' ? 'user' : ''}">
      <div class="who">${message.role === 'user' ? 'YOU' : '✦ STUDY ASSISTANT'}</div>
      ${message.role === 'user' ? `<div class="message-text">${esc(message.text)}</div>` : `<div class="md" data-chat-message="${index}">${md(message.text || (message.pending ? (message.status || "Reading your notes and thinking…") : ""))}</div>${message.pending && message.text && message.status ? `<div class="hint" role="status">${esc(message.status)}</div>` : ""}${message.error ? `<div class="hint" role="status">${esc(message.error)}${message.retryable ? ` <button type="button" class="btn light small" data-chat-retry="${index}" aria-label="Retry answer"${state.chatPending ? " disabled aria-busy=\"true\"" : ""}>${state.chatPending ? "Retrying…" : "Retry"}</button>` : ""}</div>` : ""}`}
      ${sources(message.sources)}
    </div>
  `).join('');
  return `<section class="window chat-workspace" aria-labelledby="page-title">
    <div class="workspace-toolbar">
      <div class="style-picker">
        <label for="style">Explanation style</label>
        <select id="style" aria-describedby="style-help">${options}</select>
        <span class="sr-only" id="style-help">Applies to the next reply.</span>
      </div>
      ${materialPicker()}
    </div>
    <div id="chat-log" class="chat-log" role="log" aria-label="Conversation">
      ${messages || empty('✧', 'Ask a question', 'Ask about your notes or start with a topic you want to understand.')}
    </div>
    <form id="chat-form" class="composer">
      <label class="sr-only" for="question">Your question</label>
      <input id="question" type="text" maxlength="4000" placeholder="Ask anything about your notes..." required>
      <button class="btn" type="submit"${state.chatPending ? " disabled" : ""}>Send →</button>
    </form>
  </section>`;
}
function practice() {
  if (state.quiz) return quizView();
  return win('✎ &nbsp; CREATE A PRACTICE QUIZ', `
    <form id="quiz-form">
      <div class="workspace-fields quiz-fields">
        <div class="field"><label for="quiz-topic">Topic <span class="hint">(optional)</span></label><input id="quiz-topic" type="text" maxlength="500" placeholder="e.g. photosynthesis"></div>
        <div class="field"><label for="difficulty">Difficulty</label><select id="difficulty"><option>easy</option><option selected>medium</option><option>hard</option></select></div>
        <div class="field"><label for="count">Number of questions</label><input id="count" type="number" min="1" max="20" value="5"></div>
      </div>
      ${materialPicker()}
      <div class="workspace-actions"><button class="btn" type="submit">✦ &nbsp; Generate quiz</button></div>
    </form>
  `, 'blue');
}
function quizView(){let q=state.quiz,fb=state.feedback;return `${win('✎ &nbsp; YOUR PRACTICE QUIZ',`<div class="row between"><div><h2>${fb?`You scored ${fb.score} / ${fb.total}`:'Your questions are ready ✦'}</h2><p class="hint">${fb?'Review the explanations below.':'Choose one answer for every question.'}</p></div>${fb?'<button class="btn light" id="new-quiz">Start another quiz</button>':''}</div><form id="answers-form">${q.questions.map((x,i)=>{let f=fb?.feedback.find(y=>y.question_id===x.id);return `<div class="quiz-q"><span class="kicker">QUESTION ${i+1} · ${esc(x.topic)}</span><h3>${mdi(x.question)}</h3>${Object.entries(x.options).map(([k,v])=>`<label class="option"><input type="radio" name="q-${esc(x.id)}" value="${k}" ${state.answers[x.id]===k?'checked':''} ${fb?'disabled':''} required> <span><strong>${k}.</strong> ${mdi(v)}</span></label>`).join('')}${f?`<div class="feedback"><strong>${f.correct?'✓ Correct':'✗ Not quite'} · Correct answer: ${esc(f.correct_option)}</strong><div class="md">${md(f.explanation)}</div>${sources(f.sources)}</div>`:''}</div>`}).join('')}${fb?'':'<br><button class="btn" type="submit">Submit answers →</button>'}</form>`,'blue')}`}
function paper() {
  return `<div class="stack workspace">
    <div class="no-print">${win('▥ &nbsp; PAPER SETTINGS', `
      <form id="paper-form">
        <div class="workspace-fields paper-fields">
          <div class="field"><label for="exam">Exam type</label><select id="exam"><option value="mid-semester">Mid-semester</option><option value="end-semester">End-semester</option></select></div>
          <div class="field"><label for="paper-topics">Topics <span class="hint">(comma-separated)</span></label><input id="paper-topics" type="text" placeholder="e.g. cells, mitosis"></div>
          <div class="field"><label for="duration">Duration (minutes)</label><input id="duration" type="number" min="1" max="600" value="60" required></div>
          <div class="field"><label for="marks">Total marks</label><input id="marks" type="number" step="any" min="0.01" max="1000" value="10" required></div>
        </div>
        ${materialPicker()}
        <div class="field"><label for="paper-reference">Reference paper (optional)</label><input id="paper-reference" type="file" accept="image/png,image/jpeg,image/webp,application/pdf"><button type="button" class="btn light small" id="extract-pattern">Extract marks and question pattern</button><p class="hint" id="pattern-status">Upload a photo or PDF, then review the extracted structure below.</p></div>
        <div class="paper-sections">
          <div class="row between"><strong>Sections</strong><button type="button" class="btn light small" id="add-section">+ Add section</button></div>
          <div id="sections"></div>
          <p id="marks-summary" class="hint" aria-live="polite"></p>
        </div>
        <div class="workspace-actions"><button class="btn" type="submit">✦ &nbsp; Generate paper</button></div>
      </form>
    `, 'blue')}</div>
    ${state.paper ? paperResult() : ''}
  </div>`;
}
function renderPaperParts(parts, depth=0){return parts?.length?`<ol style="list-style-type:${depth%2?'lower-roman':'lower-alpha'}">${parts.map(p=>`<li>${mdi(p.question)} <strong>(${p.marks} marks)</strong>${renderPaperParts(p.parts,depth+1)}</li>`).join('')}</ol>`:''}
function partEditor(parts, section, prefix=''){return parts.map((p,i)=>{let path=prefix?prefix+'.'+i:String(i);return `<div class="part-editor"><label>Part ${i+1} marks <input type="number" step="any" min="0.01" max="100" required value="${p.marks}" data-part="${path}" data-owner="${section}"></label> <button type="button" class="btn light small" data-part-add="${path}" data-owner="${section}">+ Subpart</button> <button type="button" class="btn light small" data-part-remove="${path}" data-owner="${section}">Remove</button>${partEditor(p.parts||[],section,path)}</div>`}).join('')}
function partList(section,path){let list=sections[section].parts ||= [];if(path!=='')for(let i of path.split('.'))list=list[+i].parts ||= [];return list}
function paperResult(){const p=state.paper;return win('▥ &nbsp; YOUR QUESTION PAPER',`<div class="row between"><div><h2>${esc(p.exam_type)} paper</h2><p class="hint">${p.duration_minutes} minutes · ${p.total_marks} marks</p></div><button id="print-paper" class="btn light small no-print">Print paper</button></div><p class="hint">Topics: ${p.topics_covered.map(esc).join(', ')}</p>${p.sections.map(s=>`<div class="paper-section"><h3>${esc(s.title)}</h3><ol>${s.questions.map(q=>`<li>${mdi(q.question)} <strong>(${q.marks} marks)</strong>${q.options?`<div class="hint">${Object.entries(q.options).map(([k,v])=>`${k}. ${mdi(v)}`).join('<br>')}</div>`:''}${renderPaperParts(q.parts)}${sources(q.sources)}</li>`).join('')}</ol></div>`).join('')}<details class="no-print"><summary>Show suggested answer key</summary><p class="hint">${esc(p.answer_key.label)}</p>${p.answer_key.answers.map((a,i)=>`<div class="key-item"><strong>Question ${i+1}:</strong> <div class="md">${md(a.answer)}</div>${a.explanation?`<div class="md">${md(a.explanation)}</div>`:''}${sources(a.sources)}</div>`).join('')}</details>`,'pink')}
function results(){const weak=state.topics.filter(t=>t.weak);return `<div class="split"><div class="stack">${win('♡ &nbsp; QUIZ HISTORY',state.attempts.length?`<div class="result-list">${state.attempts.map(a=>`<div class="result-item"><div><strong>${a.score} / ${a.total} correct</strong><div class="hint">${esc(a.created_at)} · ${a.total} questions attempted</div></div><span class="tag">${Math.round(a.score/a.total*100)}%</span></div>`).join('')}</div>`:empty('♡','No quiz results yet','Complete a practice quiz to see your progress.'),'pink')}${win('✧ &nbsp; TOPIC PERFORMANCE',state.topics.length?`${state.topics.map(t=>`<div class="quiz-q"><div class="row between"><strong>${esc(t.topic)}</strong><span>${t.correct} / ${t.total} correct ${t.weak?'· needs practice':''}</span></div><div class="progress"><span style="width:${Math.max(0,Math.min(100,t.accuracy*100))}%"></span></div></div>`).join('')}<p class="hint">Topics are AI-assigned. A few answers are not a reliable measure of ability.</p>`:empty('✧','Your topics will appear here','A little practice goes a long way.'),'blue')}</div><div class="stack">${win('✎ &nbsp; PRACTISE WEAK TOPICS',weak.length?`<form id="weak-form"><p class="hint">Choose topics for a follow-up quiz.</p>${weak.map(t=>`<label class="option"><input type="checkbox" name="topic" value="${esc(t.topic)}"> ${esc(t.topic)}</label>`).join('')}<div class="field"><label for="weak-count">Number of questions</label><input id="weak-count" type="number" min="1" max="20" value="5"></div><div class="field"><label for="weak-difficulty">Difficulty</label><select id="weak-difficulty"><option>easy</option><option selected>medium</option><option>hard</option></select></div><button class="btn" type="submit">Practise selected →</button></form>`:empty('✧','Nothing to practise yet','Weak topics will show up here after a quiz.'),'yellow')}${selector()}</div></div>`}
let sections=[{title:'Section A',question_type:'mcq',count:5,marks_per_question:2}];
function renderSections(){let el=$('#sections');if(!el)return;el.innerHTML=sections.map((s,i)=>`<div class="section-editor"><div class="field"><label for="title-${i}">Title</label><input id="title-${i}" data-section="${i}" data-key="title" value="${esc(s.title)}" required></div><div class="field"><label for="type-${i}">Type</label><select id="type-${i}" data-section="${i}" data-key="question_type">${[['mcq','MCQ'],['short','Short answer'],['long','Long answer']].map(([v,l])=>`<option value="${v}" ${s.question_type===v?'selected':''}>${l}</option>`).join('')}</select></div><div class="field"><label for="num-${i}">Questions</label><input id="num-${i}" type="number" min="1" max="30" data-section="${i}" data-key="count" value="${s.count}" required></div><div class="field"><label for="each-${i}">Marks each</label><input id="each-${i}" type="number" step="any" min="0.01" max="100" data-section="${i}" data-key="marks_per_question" value="${s.marks_per_question}" required></div><button class="btn light small" type="button" data-remove="${i}" ${sections.length===1?'disabled':''} aria-label="Remove section ${i+1}">×</button><div class="nested-editor"><button type="button" class="btn light small" data-part-add="" data-owner="${i}">+ Add subpart</button>${partEditor(s.parts||[],i)}</div></div>`).join('');marksSummary()}
function marksSummary(){let el=$('#marks-summary');if(!el)return;let sum=sections.reduce((a,s)=>a+Number(s.count)*Number(s.marks_per_question),0), target=Number($('#marks').value);el.textContent=`Calculated section marks: ${sum} / ${target} ${Math.abs(sum-target)<1e-8?'✓':'— totals must match'}`;el.style.color=Math.abs(sum-target)<1e-8?'#5d846c':'#b45d71'}

const layout = $('.layout');
const sidebar = $('#site-sidebar');
const sidebarToggle = $('#sidebar-toggle');
const sidebarToggleLabel = $('#sidebar-toggle-label');
const sidebarResize = $('#sidebar-resize');
const sidebarStorageKey = 'notesera.sidebar';
const sidebarMinWidth = 160;
const sidebarMaxWidth = 350;
let sidebarWidth;
let sidebarDrag;
const collapsedPages = new Set();

try {
  const saved = JSON.parse(localStorage.getItem(sidebarStorageKey));
  if (Number.isFinite(saved?.width) && saved.width >= sidebarMinWidth && saved.width <= sidebarMaxWidth) {
    sidebarWidth = saved.width;
    layout.style.setProperty('--sidebar-width', `${sidebarWidth}px`);
  }
  if (Array.isArray(saved?.collapsedPages)) {
    saved.collapsedPages.filter(page => typeof page === 'string' && Object.hasOwn(metadata, page))
      .forEach(page => collapsedPages.add(page));
  }
} catch {
  // The sidebar still works if saved preferences cannot be read.
}

function saveSidebar() {
  try {
    localStorage.setItem(sidebarStorageKey, JSON.stringify({width: sidebarWidth, collapsedPages: [...collapsedPages]}));
  } catch {
    // Keep changes for the current page session.
  }
}

function sidebarWidthLimit() {
  return Math.min(sidebarMaxWidth, Math.floor(window.innerWidth * 0.4));
}

function updateSidebarSize() {
  if (sidebar.hidden || window.innerWidth <= 650) return;
  const width = Math.round(sidebar.getBoundingClientRect().width);
  sidebarResize.setAttribute('aria-valuemin', sidebarMinWidth);
  sidebarResize.setAttribute('aria-valuemax', sidebarWidthLimit());
  sidebarResize.setAttribute('aria-valuenow', width);
  sidebarResize.setAttribute('aria-valuetext', `${width} pixels`);
}

function setSidebarWidth(width) {
  sidebarWidth = Math.max(sidebarMinWidth, Math.min(sidebarWidthLimit(), Math.round(width)));
  layout.style.setProperty('--sidebar-width', `${sidebarWidth}px`);
  updateSidebarSize();
}

function updateSidebar(page) {
  const collapsed = collapsedPages.has(page);
  if (collapsed && sidebar.contains(document.activeElement)) sidebarToggle.focus();
  sidebar.hidden = collapsed;
  layout.classList.toggle('sidebar-collapsed', collapsed);
  sidebarToggle.setAttribute('aria-expanded', String(!collapsed));
  sidebarToggleLabel.textContent = collapsed ? 'Show sidebar' : 'Hide sidebar';
  updateSidebarSize();
}

sidebarToggle.addEventListener('click', () => {
  const page = activePage();
  if (collapsedPages.has(page)) collapsedPages.delete(page);
  else collapsedPages.add(page);
  updateSidebar(page);
  saveSidebar();
});

sidebarResize.addEventListener('pointerdown', event => {
  if (!event.isPrimary || event.button !== 0) return;
  sidebarDrag = {id: event.pointerId, x: event.clientX, width: sidebar.getBoundingClientRect().width};
  sidebarResize.setPointerCapture(event.pointerId);
  layout.classList.add('sidebar-resizing');
});

sidebarResize.addEventListener('pointermove', event => {
  if (sidebarDrag?.id !== event.pointerId) return;
  setSidebarWidth(sidebarDrag.width + event.clientX - sidebarDrag.x);
});

sidebarResize.addEventListener('lostpointercapture', event => {
  if (sidebarDrag?.id !== event.pointerId) return;
  sidebarDrag = undefined;
  layout.classList.remove('sidebar-resizing');
  saveSidebar();
});

sidebarResize.addEventListener('keydown', event => {
  const width = sidebar.getBoundingClientRect().width;
  const sizes = {
    ArrowLeft: width - 16,
    ArrowRight: width + 16,
    Home: sidebarMinWidth,
    End: sidebarWidthLimit(),
  };
  if (!Object.hasOwn(sizes, event.key)) return;
  event.preventDefault();
  setSidebarWidth(sizes[event.key]);
  saveSidebar();
});

window.addEventListener('resize', updateSidebarSize);

function activePage() {
  const page = location.hash.slice(1);
  return Object.hasOwn(metadata, page) ? page : 'dashboard';
}

function render() {
  const page = activePage();
  $('main').dataset.page = page;
  document.querySelectorAll('nav a').forEach(link => link.classList.toggle('active', link.dataset.page === page));
  $('#page-title').innerHTML = esc(metadata[page][0]) + ' <span>✳</span>';
  $('#page-description').textContent = metadata[page][1];
  view.innerHTML = ({dashboard, documents, chat, practice, paper, results}[page])();
  updateSidebar(page);
  if (page === 'paper') renderSections();
  const log = $('#chat-log');
  if (log) log.scrollTop = log.scrollHeight;
}
async function* readChatEvents(reader) {
  const decoder = new TextDecoder();
  let pending = '';
  try {
    while (true) {
      const {done, value} = await reader.read();
      pending += decoder.decode(value, {stream: !done});
      let separator;
      while ((separator = /\r?\n\r?\n/.exec(pending))) {
        const frame = pending.slice(0, separator.index);
        pending = pending.slice(separator.index + separator[0].length);
        const lines = frame.split(/\r?\n/);
        const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
        const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart());
        if (event && data.length) yield {event, data: JSON.parse(data.join('\n'))};
      }
      if (done) break;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function submitChat() {
  if (state.chatPending) return;
  const question = $('#question').value.trim();
  if (!question) throw Error('Please enter a question.');
  const history = state.messages
    .filter(message => !message.error && !message.pending)
    .slice(-12)
    .map(({role, text}) => ({role, text: text.length <= 20000 ? text : text.slice(0, 14000) + '\n[…]\n' + text.slice(-5990)}));
  const payload = {question, history, document_ids: ids(), style: state.chatStyle};
  const reply = {role: 'assistant', text: '', pending: true, payload};
  state.messages.push({role: 'user', text: question}, reply);
  await runChat(reply);
}

// Retry re-sends the stored payload (same question, history, documents, style) and
// replaces the failed reply in place: no new user message, no appended text.
async function retryChat(index) {
  const reply = state.messages[index];
  if (state.chatPending || !reply?.payload || !reply.retryable) return;
  Object.assign(reply, {text: '', sources: undefined, error: undefined, retryable: false, status: 'Retrying with your original settings…', pending: true});
  await runChat(reply);
}

async function runChat(reply) {
  const payload = reply.payload;
  state.chatPending = true;
  const index = state.messages.indexOf(reply);
  render();
  $('#question')?.focus();

  let finished = false;
  let repaint;
  function paint() {
    repaint = undefined;
    const node = view.querySelector(`[data-chat-message="${index}"]`);
    const log = $('#chat-log');
    if (!node || !log) return;
    const follow = log.scrollHeight - log.clientHeight - log.scrollTop < 80;
    node.innerHTML = md(reply.text || reply.status || '');
    if (follow) log.scrollTop = log.scrollHeight;
  }

  try {
    const response = await fetchRetry('/ask/stream', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Accept': 'text/event-stream'},
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const err = Error(data.error?.message || 'Could not start the answer.');
      err.retryable = response.status >= 429;
      throw err;
    }
    if (!response.body || !response.headers.get('Content-Type')?.includes('text/event-stream')) {
      throw Error('The server returned an unreadable response.');
    }
    for await (const {event, data} of readChatEvents(response.body.getReader())) {
      if (event === 'status') {
        reply.status = data.message;
        if (repaint === undefined) repaint = setTimeout(paint, 0);
      } else if (event === 'delta') {
        reply.status = undefined;
        reply.text += data.text;
        if (repaint === undefined) repaint = setTimeout(paint, reply.text === data.text ? 0 : 100);
      } else if (event === 'done') {
        reply.text = data.answer;
        reply.sources = data.sources;
        finished = true;
        break;
      } else if (event === 'error') {
        const err = Error(data.message);
        err.retryable = data.retryable !== false;
        throw err;
      }
    }
    if (!finished) {
      const err = Error('The assistant is temporarily unavailable. Try again in a moment.');
      err.retryable = true;
      throw err;
    }
  } catch (err) {
    reply.error = navigator.onLine === false ? 'You appear to be offline. Check your connection, then retry.'
      : (err.message || 'The assistant is temporarily unavailable. Try again in a moment.');
    reply.retryable = err.retryable ?? true;  // network drops and cut streams are retryable
  } finally {
    clearTimeout(repaint);
    reply.pending = false;
    reply.status = undefined;
    state.chatPending = false;
    if (activePage() === 'chat') {
      const input = $('#question');
      const draft = input?.value || '';
      const focused = document.activeElement === input;
      const log = $('#chat-log');
      const previousScroll = log?.scrollTop;
      const follow = !log || log.scrollHeight - log.clientHeight - log.scrollTop < 80;
      render();
      $('#question').value = draft;
      if (focused) $('#question').focus();
      if (reply.error && reply.retryable) [...view.querySelectorAll('[data-chat-retry]')].pop()?.focus();  // move focus to Retry when an error appears
      if (!follow) $('#chat-log').scrollTop = previousScroll;
    }
  }
}

function busy(form,on){form.querySelectorAll('button[type=submit]').forEach(b=>{if(on){b.dataset.label=b.textContent;b.textContent='Working...';b.disabled=true}else{b.textContent=b.dataset.label;b.disabled=false}})}
window.addEventListener('hashchange',()=>{clear();render()});
view.addEventListener('change', e => {
  if (e.target.id === 'style') {
    state.chatStyle = e.target.value;
    try {
      localStorage.setItem(chatStyleKey, state.chatStyle);
    } catch {
      // The selection still applies for this page session.
    }
    return;
  }
  const input = e.target;
  if (input.dataset.doc) {
    if (input.checked) state.selected.add(input.dataset.doc);
    else state.selected.delete(input.dataset.doc);
    view.querySelectorAll('[data-material-summary]').forEach(label => label.textContent = materialSummary());
    view.querySelectorAll('[data-material-status]').forEach(label => label.textContent = materialStatus());
  }
  if (input.dataset.section !== undefined) {
    sections[Number(input.dataset.section)][input.dataset.key] = input.type === 'number' ? Number(input.value) : input.value;
    marksSummary();
  }
});
view.addEventListener('input',e=>{if(e.target.dataset.section!==undefined){let t=e.target;sections[+t.dataset.section][t.dataset.key]=t.type==='number'?Number(t.value):t.value;marksSummary()}if(e.target.id==='marks')marksSummary()});
view.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;clear();if(b.dataset.delete){let d=state.docs.find(x=>x.id===b.dataset.delete);if(!confirm(`Delete ${d.filename} and its indexed content?`))return;try{await api('/documents/'+encodeURIComponent(d.id),{method:'DELETE'});await refreshDocs();render();flash('Document deleted.',true)}catch(err){flash(err.message)}}if(b.id==='new-quiz'){state.quiz=null;state.feedback=null;state.answers={};render()}if(b.id==='add-section'){if(sections.length>=10){flash('You can add up to 10 sections.');return}sections.push({title:`Section ${String.fromCharCode(65+sections.length)}`,question_type:'short',count:1,marks_per_question:5});renderSections()}if(b.dataset.remove!==undefined){sections.splice(+b.dataset.remove,1);renderSections()}if(b.id==='print-paper')window.print()});
view.addEventListener('submit',async e=>{e.preventDefault();let f=e.target;clear();
if (f.id === 'chat-form') {
  try { await submitChat(); } catch (err) { flash(err.message); }
  return;
}
busy(f,true);try{
if(f.id==='upload-form'){let files=$('#files').files;let data=new FormData();for(const file of files)data.append('files',file);let result=await api('/documents',{method:'POST',body:data});await refreshDocs();render();let messages=result.documents.map(d=>`${d.filename}: ${d.status==='ready'?'ready'+(d.warning?' — '+d.warning:''):d.error}`);flash(messages.join(' · '),result.documents.every(d=>d.status==='ready'))}
if(f.id==='quiz-form'){let data=await post('/quizzes',{topic:$('#quiz-topic').value.trim(),difficulty:$('#difficulty').value,count:Number($('#count').value),document_ids:ids()});state.quiz=data;state.answers={};state.feedback=null;render()}
if(f.id==='answers-form'){let answers={};for(const q of state.quiz.questions){let v=f.querySelector(`input[name="q-${CSS.escape(q.id)}"]:checked`);if(!v)throw Error('Please answer every question.');answers[q.id]=v.value}state.answers=answers;state.feedback=await post('/quizzes/'+encodeURIComponent(state.quiz.id)+'/attempts',{answers});await refreshResults();render()}
if(f.id==='paper-form'){let total=Number($('#marks').value);if(Math.abs(sections.reduce((a,s)=>a+Number(s.count)*Number(s.marks_per_question),0)-total)>1e-8)throw Error('Section marks must add up to the total marks.');let topics=$('#paper-topics').value.split(',').map(x=>x.trim()).filter(Boolean);state.paper=await post('/papers',{exam_type:$('#exam').value,document_ids:ids(),topics,duration_minutes:Number($('#duration').value),total_marks:total,sections});render();$('#print-paper')?.scrollIntoView({behavior:'smooth',block:'center'})}
if(f.id==='weak-form'){let topics=[...f.querySelectorAll('input[name=topic]:checked')].map(x=>x.value);if(!topics.length)throw Error('Choose at least one weak topic.');state.quiz=await post('/quizzes/follow-up',{topics,document_ids:ids(),count:Number($('#weak-count').value),difficulty:$('#weak-difficulty').value});state.feedback=null;state.answers={};location.hash='practice';render()}
}catch(err){flash(err.message)}finally{if(f.isConnected)busy(f,false)}});
(async()=>{try{let [config]=await Promise.all([api('/api/config'),refreshDocs(),refreshResults()]);state.provider=config.llm_provider;if(config.llm_provider==='mock'){$('#provider').hidden=false;$('#provider').textContent='Mock mode: generated answers and questions are placeholders for testing.'}render()}catch(err){render();flash(err.message)}})();

view.addEventListener('input',e=>{let t=e.target;if(t.dataset.part!==undefined){let path=t.dataset.part.split('.'),i=+path.pop();partList(+t.dataset.owner,path.join('.'))[i].marks=Number(t.value)}});
view.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;
if(b.dataset.partAdd!==undefined){let list=partList(+b.dataset.owner,b.dataset.partAdd);list.push({marks:0.5,parts:[]});renderSections()}
if(b.dataset.partRemove!==undefined){let path=b.dataset.partRemove.split('.'),i=+path.pop();partList(+b.dataset.owner,path.join('.')).splice(i,1);renderSections()}
if(b.id==='extract-pattern'){let file=$('#paper-reference').files[0], status=$('#pattern-status');if(!file){status.textContent='Select a reference file first.';return}let data=new FormData();data.append('file',file);b.disabled=true;status.textContent='Reading reference pattern...';try{let p=await api('/papers/pattern',{method:'POST',body:data});sections=p.sections;$('#marks').value=p.total_marks;$('#duration').value=p.duration_minutes;$('#exam').value=p.exam_type;renderSections();status.textContent=p.warning}catch(err){status.textContent=err.message}finally{b.disabled=false}}
});
view.addEventListener('click', e => {
  const button = e.target.closest('button[data-chat-retry]');
  if (button) retryChat(Number(button.dataset.chatRetry)).catch(err => flash(err.message));
});
