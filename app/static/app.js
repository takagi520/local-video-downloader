'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const fragment = new URLSearchParams(location.hash.slice(1));
  const storageKey = `lvd-token-${location.port}`;
  let token = fragment.get('token') || sessionStorage.getItem(storageKey) || '';
  if (fragment.has('token')) {
    sessionStorage.setItem(storageKey, token);
    history.replaceState(null, '', location.pathname);
  }
  const savedTheme = localStorage.getItem('lvd-theme');
  if (savedTheme === 'light' || savedTheme === 'dark') document.documentElement.dataset.theme = savedTheme;
  let current = null, initialized = false, filter = 'all', stopped = false, polling = false, toastTimer;
  const active = new Set(['queued', 'downloading', 'processing']);
  const names = { queued:'等待下載', downloading:'下載中', processing:'正在合併／轉換', completed:'已完成', failed:'下載失敗', canceled:'已取消', interrupted:'上次下載中斷' };
  const toolNames = {yt_dlp:'yt-dlp', ffmpeg:'FFmpeg', ffprobe:'FFprobe', deno:'Deno'};

  function toast(message, error = false) {
    clearTimeout(toastTimer);
    $('toast').textContent = message;
    $('toast').classList.toggle('error', error);
    $('toast').hidden = false;
    toastTimer = setTimeout(() => $('toast').hidden = true, error ? 9000 : 4500);
  }
  async function api(path, body) {
    const response = await fetch(path, { method:body === undefined ? 'GET' : 'POST', headers:{'X-App-Token':token, ...(body === undefined ? {} : {'Content-Type':'application/json'})}, ...(body === undefined ? {} : {body:JSON.stringify(body)}) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '操作失敗。');
    return data;
  }
  async function action(button, fn) {
    button.disabled = true;
    try { await fn(); await refresh(); }
    catch (error) { toast(error.message, true); }
    finally { if (!stopped) button.disabled = false; }
  }
  function syncOptions(settings) {
    $('format').value = settings.format;
    $('quality').value = settings.quality;
    $('quality').disabled = settings.format !== 'video';
    $('playlist').checked = settings.playlist;
    $('skip-existing').checked = settings.skip_existing;
  }
  function options() {
    return {format:$('format').value,quality:$('quality').value,playlist:$('playlist').checked,skip_existing:$('skip-existing').checked};
  }
  function renderTools(tools) {
    $('setup').hidden = tools.ready && !tools.running && !tools.error;
    $('install-tools').disabled = tools.running;
    $('install-tools').textContent = tools.running ? '正在安裝…' : tools.ready ? '重試更新' : '安裝下載元件';
    $('tool-message').textContent = tools.error || tools.message || '約需下載數百 MB，並自動檢查 SHA-256 校驗碼。';
    $('tool-progress').hidden = !tools.running;
    if (typeof tools.progress === 'number') $('tool-progress').value = tools.progress;
    else $('tool-progress').removeAttribute('value');
    $('tool-versions').replaceChildren();
    tools.items.forEach((item) => {
      const line = document.createElement('div'); line.className = 'tool-line';
      const label = document.createElement('span'); label.textContent = toolNames[item.id];
      const value = document.createElement('span'); value.textContent = item.available ? item.version || '已就緒' : '尚未安裝';
      line.append(label,value); $('tool-versions').append(line);
    });
    $('update-tools').disabled = tools.running || current.jobs.some(j => active.has(j.status));
  }
  function createJob(job) {
    const row = document.createElement('article'); row.className = `job ${job.status}`; row.dataset.jobId = job.id;
    const icon = document.createElement('div'); icon.className = 'job-symbol'; icon.textContent = job.format === 'video' ? '↓' : '♫'; icon.setAttribute('aria-hidden','true');
    const body = document.createElement('div');
    const title = document.createElement('p'); title.className = 'job-title'; title.textContent = job.title || job.url;
    const meta = document.createElement('div'); meta.className = 'job-meta';
    const format = document.createElement('span'); format.textContent = job.format === 'video' ? `影片 · ${job.quality === 'best' ? '最高畫質' : job.quality + 'p'}` : job.format.toUpperCase();
    const status = document.createElement('span'); status.className = 'job-status'; status.textContent = names[job.status] || job.status;
    if (job.status === 'downloading' && typeof job.progress === 'number') status.textContent += ` · ${Math.round(job.progress)}%`;
    meta.append(format,status);
    if (job.playlist) { const tag = document.createElement('span'); tag.textContent = '播放清單'; meta.append(tag); }
    if (job.speed && job.status === 'downloading') { const speed = document.createElement('span'); speed.textContent = job.speed; meta.append(speed); }
    if (job.eta && job.status === 'downloading') { const eta = document.createElement('span'); eta.textContent = `剩餘 ${job.eta}`; meta.append(eta); }
    body.append(title,meta);
    if (job.status === 'downloading' || job.status === 'processing') {
      const progress = document.createElement('progress'); progress.max = 100; progress.setAttribute('aria-label','下載進度');
      if (job.status === 'downloading' && typeof job.progress === 'number') progress.value = job.progress;
      body.append(progress);
    }
    if (job.error && ['failed','interrupted'].includes(job.status)) { const error = document.createElement('p'); error.className = 'job-error'; error.textContent = job.error; body.append(error); }
    if (job.output_path && job.status === 'completed') { const path = document.createElement('p'); path.className = 'job-meta'; path.textContent = job.output_path; body.append(path); }
    row.append(icon,body);
    if (active.has(job.status) || ['failed','canceled','interrupted'].includes(job.status)) {
      const button = document.createElement('button'); button.className = 'job-action';
      const operation = active.has(job.status) ? 'cancel' : 'retry'; button.textContent = operation === 'cancel' ? '取消' : '重試';
      button.dataset.operation = operation;
      button.addEventListener('click', () => action(button, () => api(`/api/jobs/${encodeURIComponent(job.id)}/${operation}`, {})));
      row.append(button);
    }
    return row;
  }
  function renderJobs() {
    if (!current) return;
    const jobs = current.jobs;
    const running = jobs.filter(j => active.has(j.status)).length;
    const complete = jobs.filter(j => j.status === 'completed').length;
    $('job-count').textContent = jobs.length;
    $('queue-summary').textContent = jobs.length ? `${running} 個進行中 · ${complete} 個已完成` : '準備好開始新的收藏。';
    const shown = jobs.filter(j => filter === 'all' || (filter === 'active' ? active.has(j.status) : filter === 'completed' ? j.status === 'completed' : ['failed','canceled','interrupted'].includes(j.status)));
    const focused = document.activeElement;
    const focusedId = focused?.closest('.job')?.dataset.jobId;
    const focusedOperation = focused?.dataset.operation;
    $('jobs').replaceChildren(...[...shown].reverse().map(createJob));
    if (focusedId && focusedOperation) {
      const replacement = [...$('jobs').querySelectorAll('.job')].find(row => row.dataset.jobId === focusedId)?.querySelector('button');
      if (replacement?.dataset.operation === focusedOperation) replacement.focus({preventScroll:true});
    }
    $('empty').hidden = shown.length > 0;
    $('empty').querySelector('h3').textContent = jobs.length ? '這個分類目前沒有項目' : '從第一個網址開始';
    $('empty').querySelector('p').textContent = jobs.length ? '可以切換其他分類查看下載紀錄。' : '新增的下載會出現在這裡。完成、取消或失敗的項目都會保留紀錄。';
    $('clear-history').disabled = !jobs.some(j => !active.has(j.status));
  }
  async function refresh() {
    if (stopped || polling) return;
    polling = true;
    try {
      current = await api('/api/state');
      if (!initialized) { syncOptions(current.settings); initialized = true; }
      $('output-path').textContent = current.settings.output_dir;
      $('version').textContent = 'v' + current.version;
      $('connection').textContent = '● 本機已連接'; $('connection').classList.add('ready');
      renderTools(current.tools); renderJobs();
    } catch (error) {
      $('connection').textContent = '連線中斷'; $('connection').classList.remove('ready');
      if (!initialized) toast(error.message || '無法連接程式，請從桌面捷徑重新開啟。', true);
    } finally { polling = false; }
  }
  $('format').addEventListener('change', () => $('quality').disabled = $('format').value !== 'video');
  $('add').addEventListener('click', () => action($('add'), async () => {
    const urls = [...new Set($('urls').value.split(/\r?\n/).map(x => x.trim()).filter(x => x && !x.startsWith('#') && !x.startsWith(';')))];
    if (!urls.length) throw new Error('請先貼上網址或匯入 TXT 清單。');
    if (urls.length > 200) throw new Error('一次最多加入 200 個網址，請分批匯入。');
    const selected = options();
    const result = await api('/api/jobs',{urls,options:selected});
    await api('/api/settings',selected);
    $('urls').value = ''; filter = 'all';
    document.querySelectorAll('[data-filter]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.filter === filter)));
    toast(`已加入 ${result.jobs.length} 個下載項目。`);
  }));
  async function importFile(file) {
    if (!file || !file.name.toLowerCase().endsWith('.txt')) throw new Error('請選擇 TXT 網址清單。');
    if (file.size > 2 * 1024 * 1024) throw new Error('TXT 清單需小於 2 MB。');
    const bytes = new Uint8Array(await file.arrayBuffer());
    let text;
    if (bytes[0] === 255 && bytes[1] === 254) text = new TextDecoder('utf-16le').decode(bytes);
    else if (bytes[0] === 254 && bytes[1] === 255) text = new TextDecoder('utf-16be').decode(bytes);
    else { try { text = new TextDecoder('utf-8',{fatal:true}).decode(bytes); } catch { text = new TextDecoder('big5').decode(bytes); } }
    $('urls').value = [$('urls').value.trim(),text.replace(/^\uFEFF/,'').trim()].filter(Boolean).join('\n');
    toast(`已匯入 ${file.name}，確認選項後按「加入下載佇列」。`);
  }
  $('import-txt').addEventListener('click', () => $('txt-file').click());
  $('txt-file').addEventListener('change', async () => { try { await importFile($('txt-file').files[0]); } catch(e) { toast(e.message,true); } finally { $('txt-file').value = ''; } });
  ['dragenter','dragover'].forEach(type => $('dropzone').addEventListener(type,e => {e.preventDefault(); $('dropzone').classList.add('dragover');}));
  $('dropzone').addEventListener('dragleave',e => {if (!$('dropzone').contains(e.relatedTarget)) $('dropzone').classList.remove('dragover');});
  $('dropzone').addEventListener('drop',async e => { e.preventDefault(); $('dropzone').classList.remove('dragover'); try { await importFile(e.dataTransfer.files[0]); } catch(error) {toast(error.message,true);} });
  document.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => {
    filter = button.dataset.filter; document.querySelectorAll('[data-filter]').forEach(b => b.setAttribute('aria-pressed',String(b === button))); renderJobs();
  }));
  $('settings-open').addEventListener('click', () => {
    if (!current) return toast('程式尚未連接。',true);
    $('setting-output').value = current.settings.output_dir; $('setting-concurrent').value = current.settings.concurrent_downloads;
    $('setting-fragments').value = current.settings.fragment_connections; $('setting-cookies').value = current.settings.cookies_path;
    $('settings-dialog').showModal();
  });
  $('save-settings').addEventListener('click', () => action($('save-settings'),async () => {
    await api('/api/settings',{output_dir:$('setting-output').value.trim(),cookies_path:$('setting-cookies').value.trim(),concurrent_downloads:Number($('setting-concurrent').value),fragment_connections:Number($('setting-fragments').value)});
    $('settings-dialog').close(); toast('已儲存設定。');
  }));
  $('browse-folder').addEventListener('click', () => action($('browse-folder'),async () => {const result = await api('/api/pick-folder',{}); if (result.path) $('setting-output').value = result.path;}));
  $('open-folder').addEventListener('click', () => action($('open-folder'),() => api('/api/open-output',{})));
  $('about-open').addEventListener('click', () => $('about-dialog').showModal());
  document.querySelectorAll('.close-dialog').forEach(b => b.addEventListener('click',() => b.closest('dialog').close()));
  [$('install-tools'),$('update-tools')].forEach(button => button.addEventListener('click',() => action(button,async () => { await api('/api/tools/install',{}); $('about-dialog').close(); toast('開始從上游下載元件。'); })));
  $('clear-history').addEventListener('click', () => { if (confirm('清除已結束的下載紀錄？已下載的影片與防重複下載紀錄會保留。')) action($('clear-history'),() => api('/api/jobs/clear',{})); });
  $('theme').addEventListener('click', () => {const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme:dark)').matches; const theme = dark ? 'light' : 'dark'; document.documentElement.dataset.theme = theme; localStorage.setItem('lvd-theme',theme);});
  $('quit').addEventListener('click',async () => {
    if (current?.jobs.some(j => active.has(j.status)) && !confirm('目前仍有下載，離開會取消這些項目。要離開程式嗎？')) return;
    try { await api('/api/shutdown',{}); stopped = true; $('connection').textContent = '程式已關閉'; $('connection').classList.remove('ready'); document.querySelectorAll('button').forEach(b => b.disabled = true); toast('程式已關閉，可以關閉這個分頁。'); } catch(e) {toast(e.message,true);}
  });
  refresh();
  setInterval(refresh,1500);
})();
