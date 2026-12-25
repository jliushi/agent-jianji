import { useEffect, useState } from 'react';
import { defineReact, host, Icon, Modal, PagePanel, pages, useHost, useOperation, views } from '@gah/sdk';
import video from '../team-template.json';
import general from '../general-team.json';
import manifest from '../plugin.toml?raw';
import { Editor } from './Editor';

const plugin = manifest.match(/^name *= *"([^"]+)"/m)[1];
const LEGACY = 'ai-video-editing';
const LEGACY_ROLES = ['story-writer', 'clip-judge', 'editor', 'qa-gate', 'fx-researcher', 'ops'];
const leaf = path => path?.split(/[\\/]/).pop();
const matches = (team, template) => team?.me === 'boss' && template.members.every(role =>
  team.members.some(member => member.name === role.name));
const legacy = team => LEGACY_ROLES.every(name => team.members.some(member => member.name === name));
const ready = team => team?.enabled && !team.paused && team.me === 'boss' &&
  ([video.id, 'ai-video-studio', LEGACY].includes(team.template_id) || (!team.template_id && (matches(team, video) || legacy(team))));
const fresh = state => state.session_id && state.swarm && !state.swarm.view && !state.messages.length &&
  !state.running && !state.conductor?.enabled?.includes(state.session_id);

// Kinds only shape the brief. The team still decides the details from the material.
const KINDS = [
  { id: 'auto', label: '自动判断', hint: '例如：把素材剪成 30 秒竖屏短片，最精彩的动作开场，保留原声，加中文字幕。没有素材也可以，直接说主题。' },
  { id: '知识科普', label: '知识科普', hint: '例如：做一条 60 秒竖屏科普，讲清楚为什么天空是蓝色的，面向中学生，语气轻松。' },
  { id: '产品宣传', label: '产品宣传', hint: '例如：给一款便携咖啡机做 20 秒竖屏广告，突出 3 秒出咖啡、可充电、适合露营，结尾引导下单。' },
  { id: '剧情短片', label: '剧情短片', hint: '例如：一只流浪猫在雨夜找到新家的 45 秒温情故事，水彩画风，女声旁白。' },
  { id: '直播切片', label: '直播切片', hint: '例如：从选中的直播回放里找 3 个最好笑的片段，各剪成 30 秒竖屏切片，加花字标题。' },
];
const ASPECTS = [['', '画幅自动'], ['竖屏 9:16（1080x1920）', '竖屏 9:16'], ['横屏 16:9（1920x1080）', '横屏 16:9'], ['方形 1:1（1080x1080）', '方形 1:1']];
const LENGTHS = [['', '时长自动'], ['约 15 秒', '15 秒'], ['约 30 秒', '30 秒'], ['约 60 秒', '60 秒'], ['约 90 秒', '90 秒']];

function chat(view = 'chat') {
  views.select(view);
  pages.home();
}

async function applyTeam(api, session, template) {
  const studio = template.id === video.id;
  const result = await api.host.post('/api/p/swarm/templates', {
    action: 'apply', session_id: session, ...(studio ? { id: template.id } : { template }), mode: 'merge',
    include_threads: false, include_schedules: false, include_reflections: false,
    apply_boss_model: studio, require_models: studio, overwrite_rules: false,
  });
  await host.refresh();
  if (studio && template.boss?.model && !result.applied.boss_bound) {
    throw new Error(result.warnings.join(' · ') || '未能连接视频团队的 ACP 模型。');
  }
  if (!result.applied.rules_written || result.applied.members !== template.members.length) {
    throw new Error('该对话已有团队资料，请新建对话后再启用。');
  }
}

function Welcome({ api, children }) {
  const { state } = useHost();
  const { busy, run } = useOperation(api);
  const team = state.swarm?.view;
  const open = () => pages.open(plugin);
  if (ready(team)) return <div className="empty cut-welcome">
    <b>{team.template_id === LEGACY ? 'AI 视频剪辑团队' : video.name}</b>
    <span>说出想要的视频，可附素材。没有素材时，团队会写脚本、生图、配音并合成成片。</span>
    <div className="gah-starters">
      <button type="button" className="gah-starter" onClick={open}>打开视频工作台</button>
      <button type="button" className="gah-starter" onClick={() => views.select('swarm')}>查看团队动态</button>
    </div>
  </div>;
  if (team?.enabled && !team.paused && matches(team, general)) return <div className="empty">
    <b>{general.name}</b><span>在下方说出目标，可附上材料。团队会自行分工、复核，在这里交付结果。</span>
    <div className="gah-starters">
      <button type="button" className="gah-starter" onClick={open}>agent剪辑</button>
      <button type="button" className="gah-starter" onClick={() => views.select('swarm')}>查看团队动态</button>
    </div>
  </div>;
  if (!fresh(state)) return children;
  const enable = () => run(async () => {
    if (fresh(api.state()) && api.state().session_id === state.session_id) await applyTeam(api, state.session_id, general);
  });
  return <>{children}<div className="gah-starters" style={{ marginInline: 'auto' }}>
    <button type="button" className="gah-starter" onClick={open}>agent剪辑</button>
    <button type="button" className="gah-starter" disabled={busy} onClick={enable}>启用通用 Agent 团队</button>
  </div></>;
}

function Clips({ api, library }) {
  const { counts, partial, previews } = library;
  const tally = [[counts.video, '段视频'], [counts.audio, '段音频'], [counts.subtitles, '份字幕'], [counts.images, '张图片']]
    .filter(([n]) => n).map(([n, label]) => n + ' ' + label).join(' · ');
  return <div className="cut-media">
    <small>{partial && '部分扫描 · '}{tally || '未发现常用媒体文件。可以换个文件夹，或不选素材让团队生成画面。'}</small>
    {previews.length > 0 && <div className="cut-thumbs">{previews.map(item => <figure key={item.name}>
      <video controls muted playsInline preload="metadata" aria-label={item.name} src={api.fileURL(item.path)} />
      <figcaption title={item.name}>{item.name}</figcaption>
    </figure>)}</div>}
  </div>;
}
function modelChoices(catalog) {
  const choices = new Map();
  for (const row of catalog.models) {
    choices.set(row.key || row.name, row.name + (row.provider ? ' · ' + row.provider : ''));
  }
  for (const agent of catalog.acp_agents.filter(a => a.available)) {
    if (agent.name !== 'agy' && agent.name !== 'gemini') {
      choices.set(agent.model, 'ACP · ' + agent.name);
    }
    for (const model of agent.models) {
      choices.set(agent.model + ':' + model, 'ACP · ' + agent.name + ' / ' + model);
    }
    if (agent.name === 'agy') choices.set('acp:agy:gemini-helium', 'ACP · agy / gemini-helium');
  }
  return choices;
}

function RoleEditor({ api, session, live, member, onClose, onSaved }) {
  const { busy, working, run } = useOperation(api, true);
  const [initial, setInitial] = useState(null);
  const [draft, setDraft] = useState(null);
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState('');
  const target = live ? '当前团队' : '新团队模板';
  useEffect(() => {
    let current = true;
    const body = { session_id: session, name: member.name };
    const detail = live ? api.host.post('/api/p/swarm/member', body) : { member };
    const models = api.host.post('/api/p/swarm/models', live ? body : { template_id: video.id });
    Promise.all([detail, models]).then(([result, data]) => {
      if (!current) return;
      const role = result.member;
      const matches = data.models.filter(m => m.name === role.model);
      const key = role.model_key || (matches.length === 1 && matches[0].key) || role.model || '';
      const choices = modelChoices(data);
      if (key && !choices.has(key)) choices.set(key, role.model || key);
      const efforts = new Set(data.efforts);
      if (role.effort) efforts.add(role.effort);
      setCatalog({ choices, efforts });
      setInitial({ role, key });
      setDraft({ role: role.role, summary: role.summary, sop: role.sop, model: key, effort: role.effort || '' });
    }).catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [api, live, session, member.name]);

  const field = key => ({ value: draft[key], disabled: working,
    onChange: event => setDraft({ ...draft, [key]: event.target.value }) });
  const unsupportedEffort = draft?.model === 'acp:agy:gemini-helium' && draft.effort === 'max';
  const changes = {};
  if (draft) {
    for (const [key, value] of Object.entries(draft)) {
      const original = key === 'model' ? initial.key : initial.role[key] || '';
      if (value.trim() !== original) changes[key] = value.trim();
    }
  }
  const save = () => run(async () => {
    if (api.state().session_id !== session) throw new Error('会话已切换，请重新打开岗位。');
    setError('');
    const expected = Object.fromEntries(Object.keys(changes).map(key => [key, initial.role[key]]));
    if (live && 'model' in changes) expected.model_key = initial.role.model_key;
    const body = { name: member.name, expected, ...changes };
    if (live) {
      await api.host.post('/api/p/swarm/update_member', { ...body, session_id: session });
      await host.refresh();
      onSaved();
    } else {
      const result = await api.host.post('/api/p/swarm/templates', { ...body, action: 'update_member', id: video.id });
      onSaved(result.template);
    }
  }, setError);
  return <Modal className="cut-editor" label="编辑岗位" busy={working} onClose={onClose}>
    <form onSubmit={e => { e.preventDefault(); void save(); }}>
      <div className="dialog-head">
        <h2>编辑岗位 · {member.role}</h2>
        <button type="button" className="gah-icon-btn" aria-label="关闭" disabled={working} onClick={onClose}>×</button>
      </div>
      <div className="dialog-content">
        {draft ? <div className="model-grid">
          <label className="model-field wide">岗位名称
            <input {...field('role')} required maxLength={120} />
          </label>
          <label className="model-field wide">职责简介
            <textarea {...field('summary')} required rows={2} maxLength={300} />
          </label>
          <label className="model-field">模型
            <select {...field('model')}>
              <option value="">跟随老板模型</option>
              {[...catalog.choices].map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </label>
          <label className="model-field">思考强度
            <select {...field('effort')}>
              <option value="">跟随老板强度</option>
              {[...catalog.efforts].map(level => <option key={level}
                disabled={draft.model === 'acp:agy:gemini-helium' && level === 'max'}>{level}</option>)}
            </select>
          </label>
          <label className="model-field wide">工作指令（SOP）
            <textarea {...field('sop')} required rows={9} maxLength={20000} />
          </label>
        </div> : !error && <div role="status">正在读取岗位…</div>}
        {unsupportedEffort && <div role="alert">Helium 支持的最高思考强度为 xhigh，请选择可用强度。</div>}
        {error && <div role="alert">{error}</div>}
        <div className="model-actions">
          <small>{live ? '下次接单时生效' : '以后新建的视频团队使用此配置'}</small>
          <button type="button" className="secondary" onClick={onClose} disabled={working}>取消</button>
          <button type="submit" disabled={busy || unsupportedEffort || !Object.keys(changes).length ||
            ['role', 'summary', 'sop'].some(key => !draft?.[key].trim())}>
            {working ? '保存中…' : '保存到' + target}
          </button>
        </div>
      </div>
    </form>
  </Modal>;
}
function Roster({ api, session, team, template, onTemplate, useTemplate, setUseTemplate }) {
  const [selected, select] = useState(null);
  const [saved, setSaved] = useState('');
  const live = !!team && !useTemplate;
  const members = live ? team.members : template.members;
  const finish = updated => {
    if (updated) onTemplate(updated);
    select(null);
    setSaved(live ? '已保存到当前团队' : '已保存到新团队模板');
  };
  return <section>
    <div className="cut-line">
      <h3>团队分工</h3>
      {team && <div className="cut-scope" role="group" aria-label="编辑范围">
        <button type="button" aria-pressed={live} onClick={() => { setUseTemplate(false); setSaved(''); }}>当前团队</button>
        <button type="button" aria-pressed={!live} onClick={() => { setUseTemplate(true); setSaved(''); }}>新团队模板</button>
      </div>}
      {team && <button type="button" className="cut-link" onClick={() => chat('swarm')}>查看团队动态 ›</button>}
    </div>
    <div className="cut-roles">{members.map(m => {
      const active = m.status === 'running' || m.status === 'queued';
      return <button type="button" key={m.name} aria-haspopup="dialog" aria-label={'编辑' + m.role}
        onClick={() => { select(m); setSaved(''); }}>
        <b>{m.role}{active && <em>{m.status === 'running' ? '执行中' : '待执行'}</em>}<Icon name="pencil" /></b>
        <span>{m.summary}</span>
        {m.model && <small className="cut-model">{m.model}{m.effort ? ' · ' + m.effort : ''}</small>}
      </button>;
    })}</div>
    {saved && <small role="status">{saved}</small>}
    {selected && <RoleEditor api={api} session={session} live={live} member={selected}
      onClose={() => select(null)} onSaved={finish} />}
  </section>;
}

function Exports({ api, session, revision }) {
  const [files, setFiles] = useState([]);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    api.get('exports?session_id=' + encodeURIComponent(session)).then(data => {
      if (current) { setFiles(data.files); setError(''); }
    }).catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [api, session, revision]);
  if (error) return <small role="alert">{error}</small>;
  if (!files.length) return null;
  return <section><h3>工作区成片</h3>
    {selected && <video controls autoPlay playsInline preload="metadata" src={api.fileURL(selected)} />}
    <div className="cut-exports">{files.map(item => <figure key={item.file} aria-current={selected === item.file}>
      <button type="button" title={item.name} onClick={() => setSelected(item.file === selected ? '' : item.file)}>
        {item.cover ? <img alt="" src={api.fileURL(item.cover)} /> : <span className="cut-nocover"><Icon name="cut-video" /></span>}
        <span>{selected === item.file ? '收起' : '播放'}</span>
      </button>
      <figcaption title={item.file}>{item.name}</figcaption>
      <a download href={api.fileURL(item.file, { download: true })}>下载 · {(item.bytes / 1048576).toFixed(1)} MB</a>
    </figure>)}</div>
  </section>;
}

function Readiness({ tools, direct }) {
  const rows = direct ? [
    [tools.transcribe_ready && tools.subtitles_ready, '原声字幕', '请安装字幕与转写依赖'],
    [tools.tracking_ready, '人脸跟随', '请安装 OpenCV'],
    [tools.draft_ready, '剪映草稿', '请安装剪映草稿依赖'],
    [!tools.missing.length, '合成', '本机合成需要 ' + tools.missing.join('、')],
  ] : [
    [tools.video_input, 'DeepSeek 抽帧', '画面理解需要可用的 DeepSeek Flash 连接'],
    [tools.image_api, '生图 ' + tools.image_model, '未配置生图 API Key：设置 → 插件 → agent剪辑'],
    [tools.voice, '配音', '配音组件 edge-tts 未安装：设置 → 插件 → agent剪辑 → 安装依赖'],
    [!tools.missing.length, '合成', '本机合成需要 ' + tools.missing.join('、')],
  ];
  return <div className="cut-ready" aria-label="团队工具状态">{rows.map(([ok, label, help]) =>
    <small key={label} data-ok={ok ? 'yes' : 'no'} title={ok ? label + ' 可用' : help}>{label}</small>)}
  </div>;
}
function Choice({ label, value, options, onChange, disabled }) {
  return <select className="cut-select" aria-label={label} value={value} disabled={disabled}
    onChange={event => onChange(event.target.value)}>
    {options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
  </select>;
}

function Studio({ api }) {
  const { state } = useHost();
  const { busy, working, run } = useOperation(api);
  const { scope, session_id: session } = state;
  const [direct, setDirect] = useState(true);
  const [goal, setGoal] = useState('');
  const [kind, setKind] = useState('auto');
  const [aspect, setAspect] = useState('');
  const [length, setLength] = useState('');
  const [tools, setTools] = useState(null);
  const [folder, setFolder] = useState('');
  const [library, setLibrary] = useState(null);
  const [error, setError] = useState('');
  const [scanning, setScanning] = useState(false);
  const [useTemplate, setUseTemplate] = useState(false);
  const team = ready(state.swarm?.view) ? state.swarm.view : null;
  const native = window.gahDesktop?.pickDirectory;
  const canPick = native || (scope?.can_pick_directory && ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname));
  useEffect(() => {
    api.get('studio').then(setTools).catch(e => setError(e.message));
  }, [api]);
  const load = path => run(async () => {
    setError('');
    if (!path) {
      const initial = folder || scope?.workspace;
      path = native ? await native({ title: '选择素材文件夹', defaultPath: initial })
        : (await api.host.post('/api/p/web-workspaces/pick-directory', { initial })).path;
    }
    if (!path) return;
    setScanning(true);
    try {
      const data = await api.post('footage', { folder: path });
      setFolder(data.folder);
      setLibrary(data);
    } finally { setScanning(false); }
  }, setError);

  const brief = () => {
    const destination = scope?.workspace && '默认交付目录：' + scope.workspace.replace(/[\\/]+$/, '') + '/成片/';
    return [goal.trim(), kind !== 'auto' && '类型：' + kind, aspect && '画幅：' + aspect, length && '时长：' + length,
      folder.trim() ? '素材目录：' + folder.trim() : '素材：未指定，需要时由团队生成画面', destination]
      .filter(Boolean).join('\n');
  };

  const start = () => run(async () => {
    setError('');
    const initial = api.state();
    if (initial.session_id !== session) throw new Error('会话已切换，请在目标会话重试。');
    let sid = session;
    if (useTemplate || !ready(initial.swarm?.view)) {
      if (!fresh(initial)) {
        const next = await api.host.post('/api/sessions', {
          action: 'new', title: video.name, workspace: scope?.workspace, project_id: scope?.project_id || '',
        });
        api.setState(next, true);
        sid = next.session_id;
      }
      if (!fresh(api.state()) || api.state().session_id !== sid) throw new Error('请选择空白对话后重试。');
      await applyTeam(api, sid, tools.template);
    }
    if (api.state().session_id !== sid) return;
    const task = brief();
    if (goal.trim()) {
      await api.host.post('/api/run', { task, session_id: sid, attachments: [] });
      void host.refresh().catch(() => {});
    }
    chat();
    if (!goal.trim() && (folder || kind !== 'auto' || aspect || length)) host.emit('draft', task + '\n');
  }, message => {
    if (api.state().session_id === session) setError(message);
    else api.notice(message);
  });

  const picker = <>
      {canPick ? <div className="cut-pick">
        <button type="button" disabled={busy} onClick={() => load('')}>
          <Icon name="folder-open" />{folder ? '更换素材文件夹' : direct ? '选择素材文件夹' : '选择素材文件夹（可选）'}
        </button>
        {folder ? <><span title={folder}>{folder}</span>
          <button type="button" disabled={busy} aria-label="移除素材目录" onClick={() => { setFolder(''); setLibrary(null); }}>×</button></>
          : scope?.workspace && (direct || scope.workspace !== scope.default_workspace) ?
            <button type="button" disabled={busy} title={scope.workspace} onClick={() => load(scope.workspace)}>读取当前目录 · {leaf(scope.workspace)}</button>
            : direct ? null : <span>不选素材时，团队用 AI 生成画面</span>}
      </div> : <div className="cut-pick">
        <input aria-label="素材目录" value={folder} placeholder={direct ? '素材目录的完整路径' : '可选：素材目录的完整路径。不填时团队用 AI 生成画面'} disabled={busy}
          onChange={e => { setFolder(e.target.value); setLibrary(null); }} />
        <button type="button" disabled={busy || !folder.trim()} onClick={() => load(folder.trim())}>读取素材</button>
      </div>}
      {scanning ? <small role="status">正在读取素材…</small> : library && <Clips api={api} library={library} />}
  </>;
  const hint = KINDS.find(item => item.id === kind).hint;
  return <div className="cut-studio">
    <div className="cut-line cut-head">
      <h2>agent剪辑</h2>
      {tools && <Readiness tools={tools} direct={direct} />}
    </div>
    <div className="cut-modes cut-scope" role="group" aria-label="制作方式">
      <button type="button" aria-pressed={direct} onClick={() => setDirect(true)}>直接剪辑</button>
      {tools?.team_tools && <button type="button" aria-pressed={!direct} onClick={() => setDirect(false)}>团队创作</button>}
    </div>
    {error && <div role="alert">{error}</div>}
    <div hidden={!direct}>
      <Editor api={api} session={session} workspace={scope?.workspace} tools={tools} folder={folder} setFolder={setFolder} busy={busy}>
        {direct && picker}
      </Editor>
      {direct && !folder && <Exports api={api} session={session} revision={team?.total_messages} />}
    </div>
    {!direct && <>
    <form className="cut-brief" onSubmit={e => { e.preventDefault(); void start(); }}>
      <div className="cut-kinds" role="radiogroup" aria-label="视频类型">{KINDS.map(item =>
        <button type="button" key={item.id} role="radio" aria-checked={kind === item.id} disabled={working}
          onClick={() => setKind(item.id)}>{item.label}</button>)}
      </div>
      <textarea aria-label="视频要求" rows={3} value={goal} disabled={working} onChange={e => setGoal(e.target.value)}
        placeholder={hint} />
      <div className="cut-options">
        <Choice label="画幅" value={aspect} options={ASPECTS} onChange={setAspect} disabled={working} />
        <Choice label="时长" value={length} options={LENGTHS} onChange={setLength} disabled={working} />
      </div>
      {picker}
      <div className="cut-line cut-actions">
        <small title={scope?.workspace}>交付到 {scope?.project?.name || leaf(scope?.workspace) || '当前工作区'} / 成片</small>
        <button type="submit" className="cut-primary" disabled={busy || !tools || !state.swarm}>
          {goal.trim() ? (team && useTemplate ? '新建团队并开始' : '开始制作') : team && !useTemplate ? '进入团队对话' : '启用视频团队'}
        </button>
      </div>
    </form>
    {!state.swarm && <div role="alert">请在插件设置启用 Swarm 团队。</div>}
    {state.running && <small>当前对话正在执行任务，完成后可以继续。</small>}
    {team && <Exports key={session} api={api} session={session} revision={team.total_messages} />}
    {tools && <Roster key={session + ':' + Boolean(team)} api={api} session={session} team={team}
      template={tools.template} onTemplate={template => setTools({ ...tools, template })}
      useTemplate={useTemplate} setUseTemplate={setUseTemplate} />}
    </>}
  </div>;
}

function VideoPage({ api }) {
  const { state } = useHost();
  return <PagePanel api={api} label="agent剪辑" icon="cut-video" order={-20}>
    <Studio key={state.session_id} api={api} />
  </PagePanel>;
}
VideoPage.setup = api => {
  api.slots.replace('empty', ({ children }) => <Welcome api={api}>{children}</Welcome>);
};
defineReact(plugin, VideoPage);
