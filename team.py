"""Run bounded OpenCode rounds. Without arguments only verify worktrees."""
import argparse
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / 'BratanParser-team'
WORKERS = ('api', 'runtime', 'data', 'portable')
LEAD = 'coordinator'


def git(folder, *args):
    return subprocess.check_output(['git', *args], cwd=folder, text=True).strip()


def verify(role):
    folder = BASE / role
    branch = 'integration' if role == LEAD else f'team/{role}'
    common = git(folder, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not Path(common).samefile(ROOT / '.git') or git(folder, 'branch', '--show-current') != branch:
        raise SystemExit(f'Unexpected worktree: {folder}')
    if git(folder, 'status', '--porcelain'):
        raise SystemExit(f'Uncommitted changes: {folder}')
    if not (folder / '.opencode' / 'agents' / f'{role}.md').is_file():
        raise SystemExit(f'Missing profile: {role}')
    print(role, branch, git(folder, 'rev-parse', '--short', 'HEAD'), flush=True)


def run(role, phase='Выполни одну назначенную задачу или замечания ревью.'):
    verify(role)
    subprocess.run([shutil.which('opencode'), 'run', '--agent', role,
                    f'Прочти TEAM.md. {phase} Заверши сессию без ожидания других агентов.'],
                   cwd=BASE / role, check=True, stdin=subprocess.DEVNULL)
    verify(role)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=0)
    rounds = parser.parse_args().rounds
    if rounds < 0:
        parser.error('Expected a non-negative number')
    for role in (LEAD, *WORKERS):
        verify(role)
    if not rounds:
        return
    if os.name == 'nt':
        os.environ['PATH'] += os.pathsep + os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'BratanGh', 'bin')
    if not shutil.which('opencode'):
        raise SystemExit('OpenCode not found')
    subprocess.run(['gh', 'repo', 'view', '--json', 'viewerPermission'], cwd=ROOT, check=True)
    lock = BASE / 'running.lock'
    lock.touch(exist_ok=False)
    try:
        for _ in range(rounds):
            run(LEAD, 'Фаза планирования: проверь зависимости и назначь задачи через GitHub.')
            with ThreadPoolExecutor(max_workers=len(WORKERS)) as pool:
                list(pool.map(run, WORKERS))
            run(LEAD, 'Фаза ревью: проверь PR, интегрируй готовые и обнови задачи.')
    finally:
        lock.unlink()


if __name__ == '__main__':
    main()
