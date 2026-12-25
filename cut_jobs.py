"""One background edit per session. Only analyzed source files can be used for a recut."""
from pathlib import Path
import threading
import uuid

from . import autoedit, storyboard


def revise(plan, groups):
    files = {clip['video']: clip['duration'] for group in plan['outputs'] for clip in group}
    if not isinstance(groups, list) or len(groups) != len(plan['outputs']):
        raise ValueError('分镜已更新，请刷新后再试')
    outputs = []
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError('每条视频至少需要一个镜头')
        clips = []
        for raw in group:
            path = raw['video']
            if path not in files:
                raise ValueError('请重新扫描新素材')
            start = storyboard.number(raw['in'], '入点', 0, files[path])
            end = storyboard.number(raw['out'], '出点', start, files[path])
            if end - start < .03:
                raise ValueError('镜头不能短于一帧')
            clip = {'video': path, 'in': start, 'out': end, 'duration': files[path], 'audio': 'keep',
                    'note': str(raw.get('note', ''))[:300], 'cues': []}
            for cue in raw.get('cues', []):
                a = storyboard.number(cue['start'], '字幕开始', 0)
                b = storyboard.number(cue['end'], '字幕结束', a)
                if not a < b:
                    raise ValueError('字幕结束时间应大于开始时间')
                clip['cues'].append({'start': a, 'end': b, 'text': str(cue['text'])})
            clips.append(clip)
        outputs.append(clips)
    return {**plan, 'outputs': outputs}


class CutJobs:
    def __init__(self, workspaces):
        self.workspaces = workspaces
        self.lock = threading.Lock()
        self.jobs = {}

    def close(self):
        with self.lock:
            for job in self.jobs.values():
                job['stop'].set()

    def status(self, request):
        key = request['query'].get('session_id')
        if not key:
            return 400, {'error': '请选择会话'}
        with self.lock:
            return self.snapshot(self.jobs.get(key))

    @staticmethod
    def snapshot(job):
        if not job:
            return {'state': 'idle'}
        view = {key: job[key] for key in ('id', 'state', 'message', 'results')}
        if job['state'] != 'running':
            view['plan'] = job.get('plan')
        return view

    def submit(self, request):
        body = request['body']
        session = body.get('session_id')
        action = body.get('action')
        if not isinstance(session, str) or not session or action not in ('plan', 'auto', 'render', 'cancel'):
            return 400, {'error': '缺少会话或剪辑操作'}
        if body.get('output'):
            return 400, {'error': '工作台只支持导出到当前工作区的成片目录'}
        try:
            workspace = self.workspaces.context(session)['workspace']
            with self.lock:
                old = self.jobs.get(session)
                if action in ('cancel', 'render') and (not old or body.get('id') != old['id']):
                    return 409, {'error': '剪辑任务已更新，请重新读取分镜'}
                if action == 'cancel':
                    if old['state'] == 'running':
                        old['stop'].set()
                        old['message'] = '正在停止当前任务'
                    return self.snapshot(old)
                if old and old['state'] == 'running':
                    return 409, {'error': '当前会话正在剪辑'}
                for subdir in ('成片', '.agent-jianji/cuts'):
                    if not (Path(workspace) / subdir).resolve().is_relative_to(Path(workspace).resolve()):
                        raise ValueError('请选择工作区内的成片目录')
                if action == 'render':
                    if not old.get('plan') or old['workspace'] != workspace:
                        raise ValueError('工作区已更换，请重新生成分镜')
                    plan = revise(old['plan'], body['outputs'])
                    if body.get('path') and self.workspaces.directory(body['path']) != plan['path']:
                        raise ValueError('素材目录已切换，请重新生成分镜')
                    if body.get('size'):
                        plan['width'], plan['height'] = storyboard.frame_size(body['size'])
                    if 'audio_mode' in body:
                        if body['audio_mode'] not in ('original', 'denoise', 'dialogue'):
                            raise ValueError('声音模式无效')
                        plan['audio_mode'] = body['audio_mode']
                    for flag in ('draft', 'tracking'):
                        if flag in body:
                            plan[flag] = body[flag] is True
                else:
                    body['path'] = self.workspaces.directory(body.get('path'))
                    plan = None
                job = dict(id=uuid.uuid4().hex, stop=threading.Event(), state='running', message='准备剪辑',
                           plan=plan, results=[], workspace=workspace)
                self.jobs[session] = job
                if len(self.jobs) > 20:
                    oldest = next((key for key, item in self.jobs.items() if item['state'] != 'running'), None)
                    if oldest is not None:
                        self.jobs.pop(oldest)
                threading.Thread(target=self.run, args=(job, body), daemon=True).start()
                return self.snapshot(job)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            return 400, {'error': str(exc)}

    def run(self, job, body):
        def progress(message):
            with self.lock:
                if not job['stop'].is_set():
                    job['message'] = message

        def completed(result):
            with self.lock:
                job['results'] = [*job['results'], result]

        workspace = Path(job['workspace'])
        team = {'workspace': str(workspace), 'team_dir': str(workspace / '.agent-jianji')}
        try:
            plan = job['plan'] or autoedit.prepare(body, job['stop'], progress)
            job['plan'] = plan
            autoedit.checkpoint(job['stop'])
            if body['action'] == 'plan':
                state, message = 'ready', '分镜已生成'
            else:
                autoedit.render(plan, team, job['stop'], progress=progress, completed=completed)
                state, message = 'done', f'已导出 {len(job["results"])} 条视频'
        except Exception as error:
            if job['stop'].is_set():
                state, message = 'cancelled', '已停止剪辑'
            else:
                state, message = 'error', str(error)[:900]
        with self.lock:
            job.update(state=state, message=message)
