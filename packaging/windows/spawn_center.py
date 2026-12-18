"""Start a Windows center process without keeping the launcher's console pipes open."""
from pathlib import Path
import subprocess
import sys


def main():
    stdout, stderr, script, *args = sys.argv[1:]
    with open(stdout, 'ab') as out, open(stderr, 'ab') as err:
        process = subprocess.Popen(
            [sys.executable, '-u', script, *args],
            cwd=Path(script).parent,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    print(process.pid)


if __name__ == '__main__':
    main()
