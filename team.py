"""Run bounded OpenCode rounds. Without arguments only verify worktrees."""
import argparse
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent if (HERE / '.git').is_file() else HERE.parent / 'BratanParser-team'
WORKERS = ('api', 'runtime', 'data', 'portable')
LEAD = 'coordinator'


def git(folder, *args):
    return subprocess.check_output(['git', *args], cwd=folder, text=True, timeout=30).strip()


def verify(role):
    folder = BASE / role
    branch = 'integration' if role == LEAD else f'team/{role}'
    common = git(folder, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    own = git(HERE, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not Path(common).samefile(own) or git(folder, 'branch', '--show-current') != branch:
        raise SystemExit(f'Unexpected worktree: {folder}')
    if git(folder, 'status', '--porcelain'):
        raise SystemExit(f'Uncommitted changes: {folder}')
    if not (folder / '.opencode' / 'agents' / f'{role}.md').is_file():
        raise SystemExit(f'Missing profile: {role}')
    print(role, branch, git(folder, 'rev-parse', '--short', 'HEAD'), flush=True)


APPROVAL = 'План утверждаю, начинайте разработку'
HEADER = 'План раунда:\n'


def cli():
    path = Path(shutil.which('opencode') or 'missing')
    if path.suffix.lower() == '.cmd':
        path = path.parent / 'node_modules/@opencode/cli/bin/opencode.exe'
    if not path.is_file() or (os.name == 'nt' and path.suffix.lower() != '.exe'):
        raise SystemExit('OpenCode binary unavailable')
    return str(path)


def api(path):
    return json.loads(subprocess.check_output([cli(), 'api', 'get', path], timeout=30))['data']


def approved():
    sid = os.getenv('OPENCODE_SESSION_ID', '')
    if not re.fullmatch(r'ses_[\w-]+', sid) or HERE != BASE / LEAD or Path.cwd() != HERE:
        raise SystemExit('Expected coordinator chat')
    endpoint = '/api/session/' + sid
    info = api(endpoint)
    if (info['agent'] != LEAD or info.get('parentID') or info.get('fork') or
            Path(info['location']['directory']).resolve() != HERE):
        raise SystemExit('Expected primary coordinator')
    history = [m for m in api(endpoint + '/message?order=desc&limit=32')
               if m['type'] != 'idle']
    for i, msg in enumerate(history):
        if msg['type'] != 'assistant':
            break
    else:
        raise SystemExit('No approval')
    if (msg['type'] != 'user' or msg['text'].strip() != APPROVAL or msg.get('files') or
            msg.get('agents') or msg.get('skills') or i+1 >= len(history) or
            not re.fullmatch(r'msg_[\w-]+', msg['id'])):
        raise SystemExit('Explicit approval required')
    prev = history[i+1]
    if (prev['type'] != 'assistant' or prev['agent'] != LEAD or prev.get('error') or
            prev.get('finish') != 'stop'):
        raise SystemExit('Expected finished coordinator plan')
    plan = ''.join(p['text'] for p in prev['content'] if p['type'] == 'text').strip().replace('\r\n', '\n')
    if not plan.startswith(HEADER) or not plan[len(HEADER):].strip() or len(plan) > 8000:
        raise SystemExit('Missing or oversized plan')
    return msg['id'], plan


def run(role, phase, plan):
    verify(role)
    tag = f'{phase}:{role}'
    print('START', tag, flush=True)
    marker = f'TEAM_OK {tag}'
    prompt = (f'TEAM_PHASE {tag}. Прочти TEAM.md. Не запускай сессии, team.py или выпуск. '
              'План ниже уже утверждён владельцем. plan: сам создай отсутствующие задачи через gh issue create '
              'от имени владельца по этому плану, пустой список допустим, не дублируй существующие; '
              'work: выполни свою задачу; review: проверь PR и интегрируй готовые. '
              'Выполни только свою фазу. Дай краткий отчёт с номерами, проверками, рисками. '
              'При ошибках, отсутствии задачи, блокировке или отказе разрешений закончи TEAM_BLOCKED. '
              f'Только при выполнении фазы последняя отдельная строка: {marker}\n{plan}')
    env = dict(os.environ, NO_COLOR='1')
    env.pop('OPENCODE_SESSION_ID', None)
    result = subprocess.run([cli(), 'run', '--standalone', '--agent', role, prompt],
                            cwd=BASE / role, check=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=1800)
    verify(role)
    text = re.sub(r'\x1b\[[0-9;]*m', '', result.stdout.decode()).strip().replace('\r\n', '\n')
    print(tag, text[-1800:], flush=True)
    if (not text.endswith('\n' + marker) or 'TEAM_BLOCKED' in text or
            text.count(marker) != 1 or
            re.search(rb'(?i)\b(error|denied|failed|timeout)\b', result.stderr)):
        raise SystemExit(f'Unconfirmed result: {tag}')


def cycle(plan):
    run(LEAD, 'plan', plan)
    with ThreadPoolExecutor(max_workers=len(WORKERS)) as pool:
        tasks = [pool.submit(run, role, 'work', plan) for role in WORKERS]
        failed = [f'{role} ({type(error).__name__})' for role, task in zip(WORKERS, tasks)
                  if (error := task.exception())]
    if failed:
        raise SystemExit('Unconfirmed workers: ' + ', '.join(failed))
    run(LEAD, 'review', plan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approved', action='store_true')
    args = parser.parse_args()
    for role in (LEAD, *WORKERS):
        verify(role)
    if not args.approved:
        return
    message, plan = approved()
    if os.name == 'nt':
        os.environ['PATH'] += os.pathsep + os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'BratanGh', 'bin')
    permission = subprocess.check_output(['gh', 'repo', 'view', '--json', 'viewerPermission',
                                          '--jq', '.viewerPermission'], cwd=HERE, timeout=30)
    if permission.strip() not in (b'ADMIN', b'MAINTAIN', b'WRITE'):
        raise SystemExit('GitHub write access required')
    lock = BASE / 'running.lock'
    lock.touch(exist_ok=False)
    try:
        (BASE / message).touch(exist_ok=False)
    except BaseException:
        lock.unlink()
        raise
    try:
        cycle(plan)
    except SystemExit as exc:
        if str(exc) == 'Unconfirmed result: plan:coordinator':
            lock.unlink()
            raise SystemExit('STOP planning finished without confirmation; lock released') from None
        raise
    except BaseException as exc:
        raise SystemExit(f'STOP {type(exc).__name__}: {exc if isinstance(exc, SystemExit) else "check last START"}; lock retained') from None
    lock.unlink()
    print('ROUND_COMPLETE')


if __name__ == '__main__':
    main()
