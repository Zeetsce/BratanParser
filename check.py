"""Offline checks shared by developers and CI."""
import subprocess
import sys
from pathlib import Path


def main():
    for path in ('avito.py', 'team.py', 'check.py'):
        subprocess.run([sys.executable, '-m', 'py_compile', path], check=True)
    subprocess.run([sys.executable, 'avito.py', '--help'], check=True, timeout=30)
    if Path('tests').is_dir():
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], check=True, timeout=180)


if __name__ == '__main__':
    main()
