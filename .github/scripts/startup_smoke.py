"""
Startup smoke check for the production entry point (app.py).

Run from the repository root in a freshly created environment that has
only requirements.txt installed. Exits non-zero on any failure.

1. Imports every src module in its own fresh interpreter, so each must
   import on its own (catches circular imports and missing names).
2. Executes app.py once through Streamlit's script runner and fails on
   any exception (the same code path a browser session triggers).
3. Launches `streamlit run app.py` headless and waits for the health
   endpoint.
"""
import pathlib
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
PORT = 8765


def main() -> int:
    modules = sorted(f"src.{p.stem}" for p in (ROOT / "src").glob("*.py") if p.stem != "__init__")
    for mod in modules:
        r = subprocess.run([sys.executable, "-c", f"import {mod}"], cwd=ROOT,
                           capture_output=True, text=True)
        if r.returncode:
            print(f"FAIL import {mod}\n{r.stderr}")
            return 1
        print(f"ok   import {mod}")

    # `streamlit run` puts the app's directory on sys.path; AppTest does not.
    sys.path.insert(0, str(ROOT))
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    if at.exception:
        for e in at.exception:
            print("FAIL app.py raised:", e.message, *e.stack_trace[-6:], sep="\n")
        return 1
    print("ok   app.py executed without exceptions")

    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true",
         "--server.port", str(PORT)], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(60):
            if server.poll() is not None:
                print("FAIL streamlit exited early\n" + server.stdout.read())
                return 1
            try:
                body = urllib.request.urlopen(f"http://localhost:{PORT}/_stcore/health", timeout=2).read()
                if body.strip() == b"ok":
                    print("ok   streamlit server healthy")
                    return 0
            except OSError:
                pass
            time.sleep(1)
        print("FAIL health endpoint did not respond")
        return 1
    finally:
        server.terminate()


if __name__ == "__main__":
    sys.exit(main())
