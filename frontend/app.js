const state = {
  docs: [], selected: new Set(), messages: [], quiz: null, answers: {}, feedback: null,
  paper: null, papers: [], uploads: new Map(), attempts: [], topics: [],
  curriculum: new Map(), scope: '', files: [], uploading: false,
  library: {query: '', type: '', status: '', scope: 'workspace'},
  chat: {style: 'simple', draft: '', pending: false},
};
try {
  state.scope = localStorage.getItem('notesera.scope') || '';
} catch {
  // The workspace remains usable without browser storage.
}
const $=s=>document.querySelector(s), view=$('#view'), notice=$('#notice');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const api=async(path,opts={})=>{let r;try{r=await fetch(path,opts)}catch{throw Error('Could not reach the backend. Check that the server is running.')}if(r.status===204)return null;let data;try{data=await r.json()}catch{throw Error('The server returned an unreadable response.')}if(!r.ok)throw Error(data.error?.message+(data.error?.details?.length?': '+data.error.details.map(x=>x.message).join('; '):'')||'Request failed');return data};
const post=(path,data)=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
const flash=(msg,ok=false)=>{notice.innerHTML=`<div class="${ok?'notice':'error'}" role="${ok?'status':'alert'}">${esc(msg)}</div>`};
const clear=()=>notice.innerHTML='';
const win=(title,content,color='')=>`<section class="window"><div class="window-head ${color}"><span>${title}</span><span class="dots" aria-hidden="true">□ ▫ ×</span></div><div class="window-body">${content}</div></section>`;
const empty=(icon,title,text)=>`<div class="empty"><div class="empty-icon">${icon}</div><strong>${title}</strong>${text}</div>`;
function materialUnit(filename){
  if(/\.pptx$/i.test(filename))return 'slide';
  if(/\.docx$/i.test(filename))return 'section';
  return 'page';
}
function materialExtent(document){
  const unit=materialUnit(document.filename);
  return document.pages+' '+unit+(document.pages===1?'':'s');
}
const metadata = {
  dashboard: ['Welcome to NotesEra', 'Your study workspace'],
  courses: ['Courses', 'Choose a course, subject, or unit as your study scope.'],
  documents: ['Documents', 'Find, upload, and organize your study materials.'],
  chat: ['Chat with your notes', 'Ask questions and review the excerpts behind each answer.'],
  practice: ['Practice quizzes', 'Generate a quiz from your study materials.'],
  paper: ['Question papers', 'Generate and revisit practice papers.'],
  results: ['Quiz results', 'Review your attempts and topic performance.'],
};

function coursePath(id) {
  const node = state.curriculum.get(id);
  return node ? [...coursePath(node.parent_id), node] : [];
}

function scopeName(id) {
  return coursePath(id).map(node => node.name).join(' › ');
}

function withinScope(item, scope) {
  return !scope || coursePath(item.curriculum_id).some(node => node.id === scope);
}

function curriculumOptions(current, firstOptions) {
  const options = [...state.curriculum.values()].map(node => [node.id, scopeName(node.id)]);
  options.sort((a, b) => a[1].localeCompare(b[1]));
  return [...firstOptions, ...options].map(([value, label]) =>
    `<option value="${esc(value)}" ${value === current ? 'selected' : ''}>${esc(label)}</option>`
  ).join('');
}

async function refreshCurriculum() {
  async function load(kind) {
    const items = [];
    const pageSize = 200;
    while (true) {
      const response = await api(`/${kind}?limit=${pageSize}&offset=${items.length}`);
      items.push(...response[kind]);
      if (response[kind].length < pageSize) return items;
    }
  }
  const items = (await Promise.all(['courses', 'subjects', 'units'].map(load))).flat();
  state.curriculum = new Map(items.map(node => [node.id, node]));
  if (!state.curriculum.has(state.scope)) setInitialScope('');
}

function setInitialScope(id) {
  state.scope = id;
  try {
    localStorage.setItem('notesera.scope', id);
  } catch {
    // Scope still works when the browser disallows persistent storage.
  }
}

function setScope(id) {
  if (id === state.scope) return;
  setInitialScope(id);
  state.selected.clear();
  state.library.scope = 'workspace';
  const scopeControl = $('#active-scope');
  if (scopeControl) scopeControl.value = id;
  if (pageName() === 'documents') {
    $('#library-scope').value = 'workspace';
    $('#upload-destination').textContent = scopeName(id) || 'Unassigned';
    renderLibrary();
    return;
  }
  // Update the shared selector and chat context without replacing in-progress forms.
  if (!['courses', 'dashboard'].includes(pageName())) {
    updateSelector();
    return;
  }
  render();
}

function renderScope() {
  const bar = $('#study-scope');
  bar.hidden = false;
  bar.innerHTML = `<label for="active-scope">Study scope</label>
    <select id="active-scope">
      ${curriculumOptions(state.scope, [['', 'All materials']])}
    </select>`;
}

function courses() {
  const [course, subject, unit] = coursePath(state.scope);
  const columns = [
    { kind: 'course', title: 'Courses', active: course, parent: null },
    { kind: 'subject', title: 'Subjects', active: subject, parent: course },
    { kind: 'unit', title: 'Units', active: unit, parent: subject },
  ];
  return `<div class="course-grid">${columns.map(courseColumn).join('')}</div>
    <div class="workspace-actions">
      <a class="btn" href="#documents">Open document library</a>
      <a class="btn light" href="#chat">Chat with notes</a>
    </div>`;
}

function courseColumn({kind, title, active, parent}) {
  const available = kind === 'course' || parent;
  const items = [...state.curriculum.values()].filter(node =>
    node.kind === kind && node.parent_id === (parent?.id ?? null)
  );
  const content = available ? `
    <ul class="course-list">${items.length ? items.map(node => `
      <li><button type="button" class="course-option" data-scope="${esc(node.id)}"
          aria-pressed="${node.id === active?.id}">${esc(node.name)}</button></li>`).join('')
      : `<li class="hint">No ${title.toLowerCase()} added yet.</li>`}
    </ul>
    <form class="course-form" data-kind="${kind}" data-parent="${esc(parent?.id)}">
      <label for="new-${kind}">New ${kind} name</label>
      <input id="new-${kind}" name="name" type="text" maxlength="150" required>
      <button class="btn small" type="submit">Add ${kind}</button>
    </form>`
    : `<p class="hint">Choose a ${kind === 'subject' ? 'course' : 'subject'} to see its ${title.toLowerCase()}.</p>`;
  return win(title, content, 'blue');
}

function scopeDocuments() {
  return state.docs.filter(doc => withinScope(doc, state.scope));
}

function selections() {
  const docs = scopeDocuments();
  return `<div class="select-list">${docs.length ? docs.map(doc => `
    <label><input type="checkbox" data-doc="${esc(doc.id)}" ${state.selected.has(doc.id) ? 'checked' : ''}>
      ${esc(doc.filename)}</label>`).join('')
    : '<span class="hint">There are no ready documents in this scope.</span>'}</div>
    <p class="hint" data-selection-count>${selectionText()}</p>`;
}

function selectionText() {
  const count = state.selected.size;
  return count ? `${count} selected` : 'Uses all ready documents in this scope.';
}

function selector() {
  return win('Study material', `<div data-material-selector>${selections()}</div>
    <a class="btn light small" href="#documents">Manage documents</a>`, 'pink');
}

function updateSelector() {
  const material = $('[data-material-selector]');
  if (material) material.innerHTML = selections();
  updateChatContext();
}

function materialScope() {
  return {
    document_ids: state.selected.size ? [...state.selected] : null,
    curriculum_id: state.scope || null,
  };
}

async function refreshDocs() {
  state.docs = (await api('/documents')).documents;
  const available = new Set(scopeDocuments().map(doc => doc.id));
  state.selected = new Set([...state.selected].filter(id => available.has(id)));
}

async function refreshResults(){let [a,t]=await Promise.all([api('/attempts'),api('/topics/performance')]);state.attempts=a.attempts;state.topics=t.topics}

async function refreshHistory(){
  const {turns}=await api('/chat/history');
  state.messages=turns.reverse().flatMap(turn=>[
    {role:'user',text:turn.request.question},
    {role:'assistant',text:turn.result.answer,sources:turn.result.sources},
  ]);
}
async function refreshPapers(){
  state.papers=(await api('/papers')).papers;
}
function savedPapers(){
  if(!state.papers.length)return '';
  return win('Saved papers',state.papers.map(p=>'<div class="result-item"><span>'+
    esc(p.exam_type)+' · '+p.total_marks+' marks · '+esc(new Date(p.created_at.replace(' ','T')+'Z').toLocaleString())+'</span>'+
    '<button type="button" class="btn light small" data-open-paper="'+esc(p.id)+'">Open</button></div>').join(''),'blue');
}
let uploadTimer;

function watchUploads() {
  if (uploadTimer !== undefined) return;
  const pending = [...state.uploads.values()].filter(job => job.status === 'queued' || job.status === 'processing');
  if (!pending.length) return;
  uploadTimer = setTimeout(async () => {
    try {
      const results = await Promise.all(pending.map(job => api('/uploads/' + encodeURIComponent(job.id))));
      const changed = results.filter((job, index) => job.status !== pending[index].status);
      if (changed.some(job => job.status === 'ready')) await refreshDocs();
      for (const job of changed) state.uploads.set(job.id, job);
      if (changed.length) {
        renderLibrary();
        updateSelector();
        if (pageName() === 'dashboard' && changed.some(job => job.status === 'ready')) render();
        const announcement = $('#upload-announcement');
        if (announcement) {
          announcement.textContent = changed.map(job => `${job.filename} ${statusLabels[job.status]}`).join('. ');
        }
      }
    } catch (error) {
      flash(error.message);
    } finally {
      uploadTimer = undefined;
      void watchUploads();
    }
  }, 650);
}

async function restoreUploads() {
  const {uploads} = await api('/uploads?include_errors=true');
  for (const job of uploads) state.uploads.set(job.id, job);
  await refreshDocs();
}

function dashboard(){const quick=[['▤','My documents','Upload and organise your study notes.','documents'],['▧','Chat with notes','Ask questions, find answers.','chat'],['✎','MCQ practice','Put your knowledge to the test.','practice'],['▥','Question paper','Prepare for your next exam.','paper']];return `${win('✦ &nbsp; A LITTLE NOTE FOR YOU',`<div class="hero"><div class="hero-copy"><div class="kicker">YOUR LEARNING JOURNEY STARTS HERE</div><h2>Let’s make studying<br>a little more magical. <span style="color:#d68bb5">✦</span></h2><p>Upload your notes, ask questions, and practise at your own pace. Your next bright idea is waiting.</p><a class="btn" href="#documents">Add your notes &nbsp; →</a></div><div class="hero-art"><span class="art-spark">✦</span><div class="art-window"><div class="art-top">◦ ◦ ◦</div><div class="art-content">📚 <span style="color:#d59ac4">✧</span><div class="kicker">YOU’VE GOT THIS!</div></div></div></div></div>`)}<div class="section-title"><div><h2>What would you like to do?</h2><p>Pick a place to start your study session.</p></div><span class="kicker">YOUR STUDY TOOLKIT ✧</span></div><div class="card-grid">${quick.map(([i,t,d,p])=>`<a class="quick-card" href="#${p}"><div class="icon">${i}</div><h3>${t} &nbsp; ↗</h3><p>${d}</p></a>`).join('')}</div><div class="dash-bottom">${win('▤ &nbsp; RECENT DOCUMENTS',scopeDocuments().length?`<div class="doc-list">${scopeDocuments().slice(0,3).map(d=>`<div class="doc-item"><div class="doc-meta"><div class="doc-icon">▤</div><div><strong>${esc(d.filename)}</strong><div class="hint">${materialExtent(d)}</div></div></div><span class="tag">${esc(d.status)}</span></div>`).join('')}</div>`:empty('▤','A clean slate!','Upload your first document to get started.'),'blue')}${win('♡ &nbsp; YOUR PROGRESS',state.attempts.length?`<p><strong>${state.attempts.length}</strong> quiz attempt${state.attempts.length===1?'':'s'} so far.</p><a href="#results" class="btn light small">See results →</a>`:empty('✧','Every journey starts somewhere','Complete a quiz to see your progress here.'),'pink')}</div>`}
const statusLabels = { queued: 'Queued', processing: 'Processing', ready: 'Ready', error: 'Failed' };
const styles = {
  simple: 'Simple and clear',
  detailed: 'Detailed',
  'exam-oriented': 'Exam-oriented',
};

function sourceLabel(source) {
  return `${source.filename} · ${materialUnit(source.filename)} ${source.page}`;
}

function sources(items) {
  if (!items?.length) return '';
  return `<div class="sources" aria-label="Sources">
    ${items.map((source, index) => `<details class="citation">
      <summary><span class="citation-index">${index + 1}</span> ${esc(sourceLabel(source))}</summary>
      <blockquote>${esc(source.excerpt)}</blockquote>
    </details>`).join('')}
  </div>`;
}

function libraryRows() {
  const filter = state.library;
  const scope = filter.scope === 'workspace' ? state.scope : filter.scope;
  const query = filter.query.trim().toLowerCase();
  const pending = [...state.uploads.values()].filter(job => job.status !== 'ready');
  return [...pending, ...state.docs].filter(item => {
    const extension = item.filename.split('.').pop().toLowerCase();
    const matchesScope = scope === 'unassigned' ? !item.curriculum_id : withinScope(item, scope);
    return matchesScope && (!query || item.filename.toLowerCase().includes(query))
      && (!filter.type || extension === filter.type)
      && (!filter.status || item.status === filter.status);
  });
}

function libraryContents() {
  const items = libraryRows();
  if (!items.length) {
    return `<p class="library-empty">${state.docs.length || state.uploads.size
      ? 'No documents match these filters.' : 'Upload a document to get started.'}</p>`;
  }
  return items.map(doc => {
    const ready = doc.status === 'ready';
    const detail = doc.error || doc.warning || state.uploads.get(doc.id)?.warning;
    return `<article class="library-item">
      <div class="library-item-heading">
        <strong>${esc(doc.filename)}</strong>
        <span class="tag status-${esc(doc.status)}">${statusLabels[doc.status] ?? esc(doc.status)}</span>
      </div>
      <p class="hint">${esc(scopeName(doc.curriculum_id) || 'Unassigned')}${ready ? ' · '+materialExtent(doc) : ''}</p>
      ${detail ? `<p class="${doc.status === 'error' ? 'file-error' : 'hint'}">${esc(detail)}</p>` : ''}
      ${ready ? `<div class="library-item-actions">
        <label for="assign-${esc(doc.id)}">Move or assign</label>
        <select id="assign-${esc(doc.id)}" data-assign="${esc(doc.id)}"
            aria-label="Move or assign ${esc(doc.filename)}">
          ${curriculumOptions(doc.curriculum_id || '', [['', 'Unassigned']])}
        </select>
        <button class="btn light small" type="button" data-delete="${esc(doc.id)}"
            aria-label="Delete ${esc(doc.filename)}">Delete</button>
      </div>` : ''}
    </article>`;
  }).join('');
}

function renderLibrary() {
  const list = $('#document-list');
  if (list) list.innerHTML = libraryContents();
}

function stagedFiles() {
  return state.files.length
    ? state.files.map(file => esc(file.name)).join(', ')
    : 'No files selected.';
}

function documents() {
  const library = win('Document library', `
    <div class="library-filters">
      <div class="library-filter filter-search">
        <label for="library-search">Search by filename</label>
        <input id="library-search" type="search" value="${esc(state.library.query)}" placeholder="e.g. lecture">
      </div>
      <div class="library-filter">
        <label for="library-scope">Filter by course, subject or unit</label>
        <select id="library-scope">
          ${curriculumOptions(state.library.scope, [
            ['workspace', 'Current study scope'], ['', 'All materials'], ['unassigned', 'Unassigned'],
          ])}
        </select>
      </div>
      <div class="library-filter">
        <label for="library-type">File type</label>
        <select id="library-type">
          ${[['', 'All types'], ['pdf', 'PDF'], ['pptx', 'PowerPoint'], ['docx', 'Word']].map(([id, label]) =>
            `<option value="${id}" ${id === state.library.type ? 'selected' : ''}>${label}</option>`
          ).join('')}
        </select>
      </div>
      <div class="library-filter">
        <label for="library-status">Status</label>
        <select id="library-status">
          ${[['', 'All statuses'], ...Object.entries(statusLabels)].map(([id, label]) =>
            `<option value="${id}" ${id === state.library.status ? 'selected' : ''}>${label}</option>`
          ).join('')}
        </select>
      </div>
    </div>
    <div id="document-list" class="doc-list">${libraryContents()}</div>`, 'blue');
  const upload = win('Upload documents', `
    <p class="hint">Destination <strong id="upload-destination">${esc(scopeName(state.scope) || 'Unassigned')}</strong></p>
    <form id="upload-form">
      <div id="dropzone" class="dropzone">
        <label for="files">Drop files here or choose files</label>
        <p id="file-types" class="hint">PDF, PowerPoint (.pptx) and Word (.docx)</p>
        <input id="files" type="file" accept=".pdf,.pptx,.docx" multiple aria-describedby="file-types">
      </div>
      <p id="staged-files" class="hint" role="status">${stagedFiles()}</p>
      <button class="btn pink" type="submit" ${!state.files.length || state.uploading ? 'disabled' : ''}>
        ${state.uploading ? 'Uploading…' : 'Upload documents'}
      </button>
    </form>
    <div id="upload-announcement" class="sr-only" role="status"></div>`, 'pink');
  return `<div class="split library-layout"><div>${library}</div><div>${upload}</div></div>`;
}

function stageFiles(files) {
  if (state.uploading) return;
  state.files = [...files];
  $('#staged-files').innerHTML = stagedFiles();
  $('#upload-form button').disabled = !state.files.length;
}

async function submitUpload() {
  if (state.uploading || !state.files.length) return;
  const scope = state.scope;
  const data = new FormData();
  for (const file of state.files) data.append('files', file);
  const params = new URLSearchParams({background: 'true'});
  if (scope) params.set('curriculum_id', scope);
  state.uploading = true;
  try {
    const {documents} = await api('/documents?' + params, {method: 'POST', body: data});
    for (const job of documents) {
      state.uploads.set(job.id || Symbol(), {...job, curriculum_id: scope || null});
    }
    state.files = [];
    if (pageName() === 'documents') {
      const form = $('#upload-form');
      form.reset();
      $('#staged-files').innerHTML = stagedFiles();
      const failed = documents.filter(job => job.status === 'error').length;
      const queued = documents.length - failed;
      flash(failed ? `${queued} queued, ${failed} failed. See the document library for details.`
        : `${queued} ${queued === 1 ? 'file' : 'files'} queued.`, !failed);
      renderLibrary();
    }
    void watchUploads();
  } finally {
    state.uploading = false;
  }
}

function chatContext() {
  const picked = scopeDocuments().filter(doc => state.selected.has(doc.id));
  const materials = picked.length ? picked.map(doc => doc.filename).join(', ') : selectionText();
  return `<strong>${esc(scopeName(state.scope) || 'All materials')}</strong>
    <span>${esc(materials)}</span><span>${esc(styles[state.chat.style])}</span>`;
}

function updateChatContext() {
  const element = $('#chat-context');
  if (element) element.innerHTML = chatContext();
}

function chatMessages() {
  if (!state.messages.length) {
    return '<p class="library-empty">Ask a question about your notes to get started.</p>';
  }
  return state.messages.map(message => `
    <div class="bubble ${message.role === 'user' ? 'user' : ''}">
      <div class="who">${message.role === 'user' ? 'You' : 'NotesEra'}</div>
      <div>${esc(message.text)}</div>
      ${sources(message.sources)}
    </div>`).join('');
}

function chat() {
  const styleOptions = Object.entries(styles).map(([value, label]) => `
    <option value="${value}" ${value === state.chat.style ? 'selected' : ''}>${label}</option>`).join('');
  return `<div class="split chat-layout">
    <section class="window chat-panel" aria-label="Chat with your notes">
      <div class="window-head">Chat with notes</div>
      <div id="chat-context" class="chat-context" aria-label="Using these materials">${chatContext()}</div>
      <div id="chat-log" class="chat-log" role="log" tabindex="0">${chatMessages()}</div>
      <p id="chat-status" class="chat-status" role="status">${state.chat.pending ? 'Looking through your notes…' : ''}</p>
      <form id="chat-form" class="composer">
        <label class="sr-only" for="question">Your question</label>
        <input id="question" type="text" maxlength="4000" value="${esc(state.chat.draft)}"
          placeholder="Ask a question about your notes" required>
        <button class="btn" type="submit" ${state.chat.pending ? 'disabled' : ''}>Send</button>
      </form>
    </section>
    <div class="stack">
      ${selector()}
      ${win('Explanation style', `<div class="field">
        <label for="style">How should NotesEra explain?</label>
        <select id="style">${styleOptions}</select>
      </div>`, 'blue')}
    </div>
  </div>`;
}

function updateChatLog() {
  const log = $('#chat-log');
  if (!log) return;
  log.innerHTML = chatMessages();
  log.scrollTop = log.scrollHeight;
  $('#chat-status').textContent = state.chat.pending ? 'Looking through your notes…' : '';
  $('#chat-form button').disabled = state.chat.pending;
}

async function submitQuestion() {
  if (state.chat.pending) return;
  const input = $('#question');
  const question = input.value.trim();
  if (!question) throw Error('Enter a question.');
  const payload = {question, style: state.chat.style, ...materialScope()};
  state.chat.pending = true;
  state.chat.draft = '';
  input.value = '';
  input.focus();
  state.messages.push({role: 'user', text: question});
  updateChatLog();
  try {
    const result = await post('/ask', payload);
    state.messages.push({role: 'assistant', text: result.answer, sources: result.sources});
  } catch (error) {
    state.messages.push({role: 'assistant', text: 'Could not answer. ' + error.message});
  } finally {
    state.chat.pending = false;
    updateChatLog();
  }
}

function practice(){if(state.quiz)return quizView();return `<div class="split"><div>${win('✎ &nbsp; CREATE A PRACTICE QUIZ',`<p class="hint">Choose a topic or selected notes to make a practice session.</p><form id="quiz-form"><div class="field"><label for="quiz-topic">Topic <span class="hint">(optional)</span></label><input id="quiz-topic" type="text" maxlength="500" placeholder="e.g. photosynthesis"></div><div class="row"><div class="field" style="flex:1"><label for="difficulty">Difficulty</label><select id="difficulty"><option>easy</option><option selected>medium</option><option>hard</option></select></div><div class="field" style="flex:1"><label for="count">Number of questions</label><input id="count" type="number" min="1" max="20" value="5"></div></div><button class="btn" type="submit">✦ &nbsp; Generate quiz</button></form>`,'blue')}</div><div class="stack">${selector()}${win('♡ &nbsp; A LITTLE REMINDER','<p class="hint">Practice is progress. Take your time and learn from every answer.</p>','pink')}</div></div>`}
function quizView(){let q=state.quiz,fb=state.feedback;return `${win('✎ &nbsp; YOUR PRACTICE QUIZ',`<div class="row between"><div><h2>${fb?`You scored ${fb.score} / ${fb.total}`:'Your questions are ready ✦'}</h2><p class="hint">${fb?'Review the explanations below.':'Choose one answer for every question.'}</p></div>${fb?'<button class="btn light" id="new-quiz">Start another quiz</button>':''}</div><form id="answers-form">${q.questions.map((x,i)=>{let f=fb?.feedback.find(y=>y.question_id===x.id);return `<div class="quiz-q"><span class="kicker">QUESTION ${i+1} · ${esc(x.topic)}</span><h3>${esc(x.question)}</h3>${Object.entries(x.options).map(([k,v])=>`<label class="option"><input type="radio" name="q-${esc(x.id)}" value="${k}" ${state.answers[x.id]===k?'checked':''} ${fb?'disabled':''} required> <span><strong>${k}.</strong> ${esc(v)}</span></label>`).join('')}${f?`<div class="feedback"><strong>${f.correct?'✓ Correct':'✗ Not quite'} · Correct answer: ${esc(f.correct_option)}</strong><p>${esc(f.explanation)}</p>${sources(f.sources)}</div>`:''}</div>`}).join('')}${fb?'':'<br><button class="btn" type="submit">Submit answers →</button>'}</form>`,'blue')}`}
function paper(){return `<div class="split"><div class="stack">${win('▥ &nbsp; PAPER SETTINGS',`<form id="paper-form"><div class="row"><div class="field" style="flex:1"><label for="exam">Exam type</label><select id="exam"><option value="mid-semester">Mid-semester</option><option value="end-semester">End-semester</option></select></div><div class="field" style="flex:1"><label for="paper-topics">Topics <span class="hint">(comma-separated)</span></label><input id="paper-topics" type="text" placeholder="e.g. cells, mitosis"></div></div><div class="row"><div class="field" style="flex:1"><label for="duration">Duration (minutes)</label><input id="duration" type="number" min="1" max="600" value="60" required></div><div class="field" style="flex:1"><label for="marks">Total marks</label><input id="marks" type="number" min="1" max="1000" value="10" required></div></div><div class="row between"><strong>Sections</strong><button type="button" class="btn light small" id="add-section">+ Add section</button></div><div id="sections"></div><p id="marks-summary" class="hint" aria-live="polite"></p><button class="btn" type="submit">✦ &nbsp; Generate paper</button></form>`,'blue')}${state.paper?paperResult():''}</div><div class="stack">${savedPapers()}${selector()}${win('✧ &nbsp; BEFORE YOU BEGIN','<p class="hint">Section marks must add up to your total. Generated papers and answer keys should be reviewed.</p>','pink')}</div></div>`}
function paperResult(){const p=state.paper;return win('▥ &nbsp; YOUR QUESTION PAPER',`<div class="row between"><div><h2>${esc(p.exam_type)} paper</h2><p class="hint">${p.duration_minutes} minutes · ${p.total_marks} marks</p></div><button id="print-paper" class="btn light small no-print">Print paper</button></div><p class="hint">Topics: ${p.topics_covered.map(esc).join(', ')}</p>${p.sections.map(s=>`<div class="paper-section"><h3>${esc(s.title)}</h3><ol>${s.questions.map(q=>`<li>${esc(q.question)} <strong>(${q.marks} marks)</strong>${q.options?`<div class="hint">${Object.entries(q.options).map(([k,v])=>`${k}. ${esc(v)}`).join('<br>')}</div>`:''}${sources(q.sources)}</li>`).join('')}</ol></div>`).join('')}<details class="no-print"><summary>Show suggested answer key</summary><p class="hint">${esc(p.answer_key.label)}</p>${p.answer_key.answers.map((a,i)=>`<p><strong>Question ${i+1}:</strong> ${esc(a.answer)} ${sources(a.sources)}</p>`).join('')}</details>`,'pink')}
function results(){const weak=state.topics.filter(t=>t.weak);return `<div class="split"><div class="stack">${win('♡ &nbsp; QUIZ HISTORY',state.attempts.length?`<div class="result-list">${state.attempts.map(a=>`<div class="result-item"><div><strong>${a.score} / ${a.total} correct</strong><div class="hint">${esc(a.created_at)} · ${a.total} questions attempted</div></div><span class="tag">${Math.round(a.score/a.total*100)}%</span></div>`).join('')}</div>`:empty('♡','No quiz results yet','Complete a practice quiz to see your progress.'),'pink')}${win('✧ &nbsp; TOPIC PERFORMANCE',state.topics.length?`${state.topics.map(t=>`<div class="quiz-q"><div class="row between"><strong>${esc(t.topic)}</strong><span>${t.correct} / ${t.total} correct ${t.weak?'· needs practice':''}</span></div><div class="progress"><span style="width:${Math.max(0,Math.min(100,t.accuracy*100))}%"></span></div></div>`).join('')}<p class="hint">Topics are AI-assigned. A few answers are not a reliable measure of ability.</p>`:empty('✧','Your topics will appear here','A little practice goes a long way.'),'blue')}</div><div class="stack">${win('✎ &nbsp; PRACTISE WEAK TOPICS',weak.length?`<form id="weak-form"><p class="hint">Choose topics for a follow-up quiz.</p>${weak.map(t=>`<label class="option"><input type="checkbox" name="topic" value="${esc(t.topic)}"> ${esc(t.topic)}</label>`).join('')}<div class="field"><label for="weak-count">Number of questions</label><input id="weak-count" type="number" min="1" max="20" value="5"></div><div class="field"><label for="weak-difficulty">Difficulty</label><select id="weak-difficulty"><option>easy</option><option selected>medium</option><option>hard</option></select></div><button class="btn" type="submit">Practise selected →</button></form>`:empty('✧','Nothing to practise yet','Weak topics will show up here after a quiz.'),'yellow')}${selector()}</div></div>`}
let sections=[{title:'Section A',question_type:'mcq',count:5,marks_per_question:2}];
function renderSections(){let el=$('#sections');if(!el)return;el.innerHTML=sections.map((s,i)=>`<div class="section-editor"><div class="field"><label for="title-${i}">Title</label><input id="title-${i}" data-section="${i}" data-key="title" value="${esc(s.title)}" required></div><div class="field"><label for="type-${i}">Type</label><select id="type-${i}" data-section="${i}" data-key="question_type">${[['mcq','MCQ'],['short','Short answer'],['long','Long answer']].map(([v,l])=>`<option value="${v}" ${s.question_type===v?'selected':''}>${l}</option>`).join('')}</select></div><div class="field"><label for="num-${i}">Questions</label><input id="num-${i}" type="number" min="1" max="30" data-section="${i}" data-key="count" value="${s.count}" required></div><div class="field"><label for="each-${i}">Marks each</label><input id="each-${i}" type="number" min="1" max="100" data-section="${i}" data-key="marks_per_question" value="${s.marks_per_question}" required></div><button class="btn light small" type="button" data-remove="${i}" ${sections.length===1?'disabled':''} aria-label="Remove section ${i+1}">×</button></div>`).join('');marksSummary()}
function marksSummary(){let el=$('#marks-summary');if(!el)return;let sum=sections.reduce((a,s)=>a+Number(s.count)*Number(s.marks_per_question),0), target=Number($('#marks').value);el.textContent=`Calculated section marks: ${sum} / ${target} ${sum===target?'✓':'— totals must match'}`;el.style.color=sum===target?'#255536':'#81233e'}
function pageName() {
  const hash = location.hash.slice(1);
  return Object.hasOwn(metadata, hash) ? hash : 'dashboard';
}

function render() {
  const page = pageName();
  document.querySelectorAll('nav a[data-page]').forEach(link => {
    const current = link.dataset.page === page;
    link.classList.toggle('active', current);
    if (current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  $('#page-title').textContent = metadata[page][0];
  $('#page-description').textContent = metadata[page][1];
  renderScope();
  view.innerHTML = ({dashboard, courses, documents, chat, practice, paper, results}[page])();
  if (page === 'paper') renderSections();
  if (page === 'chat') {
    const log = $('#chat-log');
    log.scrollTop = log.scrollHeight;
  }
}

function busy(form, on) {
  const button = form.querySelector('button[type=submit]');
  if (!button) return;
  if (on) button.dataset.label = button.textContent;
  button.textContent = on ? 'Working…' : button.dataset.label;
  button.disabled = on;
}

window.addEventListener('hashchange', () => {
  clear();
  render();
});

$('#study-scope').addEventListener('change', event => setScope(event.target.value));

function updatePaperSection(input) {
  if (input.dataset.section === undefined) return;
  const section = sections[Number(input.dataset.section)];
  section[input.dataset.key] = input.type === 'number' ? Number(input.value) : input.value;
  marksSummary();
}

view.addEventListener('change', async event => {
  const input = event.target;
  if (input.dataset.doc) {
    if (input.checked) state.selected.add(input.dataset.doc);
    else state.selected.delete(input.dataset.doc);
    view.querySelectorAll('[data-selection-count]').forEach(node => node.textContent = selectionText());
    updateChatContext();
  }
  if (input.id === 'files') stageFiles(input.files);
  if (input.id === 'style') {
    state.chat.style = input.value;
    updateChatContext();
  }
  const filters = {'library-scope': 'scope', 'library-type': 'type', 'library-status': 'status'};
  if (Object.hasOwn(filters, input.id)) {
    state.library[filters[input.id]] = input.value;
    renderLibrary();
  }
  if (input.dataset.assign) {
    clear();
    const doc = state.docs.find(item => item.id === input.dataset.assign);
    input.disabled = true;
    try {
      const assignment = await api('/documents/' + encodeURIComponent(doc.id) + '/curriculum', {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({curriculum_id: input.value || null}),
      });
      doc.curriculum_id = assignment.curriculum_id;
      if (!withinScope(doc, state.scope)) state.selected.delete(doc.id);
      renderLibrary();
      updateSelector();
      flash('Document assignment saved.', true);
    } catch (error) {
      input.value = doc.curriculum_id || '';
      flash(error.message);
    } finally {
      input.disabled = false;
    }
  }
  if (input.tagName === 'SELECT') updatePaperSection(input);
});

view.addEventListener('input', event => {
  const input = event.target;
  if (input.id === 'library-search') {
    state.library.query = input.value;
    renderLibrary();
  }
  if (input.id === 'question') state.chat.draft = input.value;
  updatePaperSection(input);
  if (input.id === 'marks') marksSummary();
});

view.addEventListener('dragover', event => {
  const zone = event.target.closest('#dropzone');
  if (!zone || !event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = state.uploading ? 'none' : 'copy';
  zone.classList.toggle('drag-active', !state.uploading);
});
view.addEventListener('dragleave', event => {
  const zone = event.target.closest('#dropzone');
  if (zone && !zone.contains(event.relatedTarget)) zone.classList.remove('drag-active');
});
view.addEventListener('drop', event => {
  const zone = event.target.closest('#dropzone');
  if (!zone || !event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  zone.classList.remove('drag-active');
  stageFiles(event.dataTransfer.files);
});

view.addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button || button.type === 'submit') return;
  clear();
  if (button.dataset.scope) {
    setScope(button.dataset.scope);
    view.querySelector(`[data-scope="${CSS.escape(button.dataset.scope)}"]`)?.focus();
  }
  if (button.dataset.delete) {
    const doc = state.docs.find(item => item.id === button.dataset.delete);
    if (!confirm(`Delete ${doc.filename} and its indexed content?`)) return;
    try {
      await api('/documents/' + encodeURIComponent(doc.id), {method: 'DELETE'});
      state.uploads.delete(doc.id);
      await refreshDocs();
      renderLibrary();
      updateSelector();
      flash('Document deleted.', true);
    } catch (error) {
      flash(error.message);
    }
  }
  if (button.id === 'new-quiz') {
    state.quiz = null;
    state.feedback = null;
    state.answers = {};
    render();
  }
  if (button.id === 'add-section') {
    if (sections.length >= 10) return flash('You can add up to 10 sections.');
    sections.push({title: `Section ${String.fromCharCode(65 + sections.length)}`,
      question_type: 'short', count: 1, marks_per_question: 5});
    renderSections();
  }
  if (button.dataset.remove !== undefined) {
    sections.splice(Number(button.dataset.remove), 1);
    renderSections();
  }
  if (button.dataset.openPaper) {
    try {
      state.paper = await api('/papers/' + encodeURIComponent(button.dataset.openPaper));
      render();
    } catch (error) {
      flash(error.message);
    }
  }
  if (button.id === 'print-paper') window.print();
});

async function createCourseItem(form) {
  const name = new FormData(form).get('name').trim();
  if (!name) throw Error('Enter a name.');
  const {kind, parent} = form.dataset;
  const item = await post(`/${kind}s`, {name, parent_id: parent || null});
  state.curriculum.set(item.id, item);
  setScope(item.id);
  if (pageName() !== 'courses') renderScope();
  flash(`Added ${item.name}.`, true);
}

view.addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.target;
  clear();
  if (form.id === 'chat-form') {
    try {
      await submitQuestion();
    } catch (error) {
      flash(error.message);
    }
    return;
  }
  busy(form, true);
  try {
    if (form.matches('.course-form')) await createCourseItem(form);
    if (form.id === 'upload-form') await submitUpload();
    if (form.id === 'quiz-form') {
      state.quiz = await post('/quizzes', {
        topic: $('#quiz-topic').value.trim(),
        difficulty: $('#difficulty').value,
        count: Number($('#count').value),
        ...materialScope(),
      });
      state.answers = {};
      state.feedback = null;
      render();
    }
    if (form.id === 'answers-form') {
      const answers = Object.fromEntries(new FormData(form));
      const selectedAnswers = Object.fromEntries(Object.entries(answers).map(([key, value]) => [key.slice(2), value]));
      if (Object.keys(selectedAnswers).length !== state.quiz.questions.length) {
        throw Error('Please answer every question.');
      }
      state.answers = selectedAnswers;
      state.feedback = await post('/quizzes/' + encodeURIComponent(state.quiz.id) + '/attempts', {
        answers: selectedAnswers,
      });
      await refreshResults();
      render();
    }
    if (form.id === 'paper-form') {
      const total = Number($('#marks').value);
      if (sections.reduce((sum, s) => sum + Number(s.count) * Number(s.marks_per_question), 0) !== total) {
        throw Error('Section marks must add up to the total marks.');
      }
      const topics = $('#paper-topics').value.split(',').map(topic => topic.trim()).filter(Boolean);
      state.paper = await post('/papers', {
        exam_type: $('#exam').value,
        topics,
        duration_minutes: Number($('#duration').value),
        total_marks: total,
        sections,
        ...materialScope(),
      });
      await refreshPapers();
      render();
      $('#print-paper')?.scrollIntoView({behavior: 'smooth', block: 'center'});
    }
    if (form.id === 'weak-form') {
      const topics = new FormData(form).getAll('topic');
      if (!topics.length) throw Error('Choose at least one weak topic.');
      state.quiz = await post('/quizzes/follow-up', {
        topics,
        count: Number($('#weak-count').value),
        difficulty: $('#weak-difficulty').value,
        ...materialScope(),
      });
      state.feedback = null;
      state.answers = {};
      location.hash = 'practice';
      render();
    }
  } catch (error) {
    flash(error.message);
  } finally {
    if (form.isConnected) busy(form, false);
    if (form.id === 'upload-form' && $('#upload-form')) {
      const button = $('#upload-form button');
      button.disabled = !state.files.length || state.uploading;
      button.textContent = 'Upload documents';
    }
  }
});

async function initialize() {
  try {
    const [config] = await Promise.all([
      api('/api/config'), refreshCurriculum(), restoreUploads(),
      refreshResults(), refreshHistory(), refreshPapers(),
    ]);
    if (state.papers.length) state.paper = await api('/papers/' + encodeURIComponent(state.papers[0].id));
    if (config.llm_provider === 'mock') {
      const provider = $('#provider');
      provider.hidden = false;
      provider.textContent = 'Mock mode: generated answers and questions are placeholders for testing.';
    }
    render();
    void watchUploads();
  } catch (error) {
    render();
    flash(error.message);
  }
}

void initialize();
