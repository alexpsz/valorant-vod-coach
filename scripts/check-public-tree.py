"""Reject private paths in the Git index. Run before every public commit/push."""
from pathlib import Path
import re
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
names = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split('\0')
private_dirs = {'work', 'outputs', '.tools', 'private', 'local-notes', 'consultation', 'acceptance', 'video', '.venv', 'venv'}
private_names = {'PROJECT_MEMORY.md', 'MAINTENANCE.md', '.env'}
private_suffixes = {'.mkv', '.mp4', '.mov', '.wav', '.m4a', '.aac', '.flac', '.pdf', '.docx', '.zip', '.log', '.pem', '.key'}
errors = []
for name in filter(None, names):
    p = Path(name)
    if p.parts[0] in private_dirs or p.name in private_names or p.suffix.lower() in private_suffixes or '.local.' in p.name or (p.name.startswith('.env.') and p.name != '.env.example'):
        errors.append(f'Private file in index: {name}')
        continue
    # Inspect the bytes that will be committed, not a possibly different worktree.
    data = subprocess.check_output(['git', 'show', ':' + name], cwd=root)
    if len(data) > 2_000_000:
        errors.append(f'Unexpected large source file: {name}')
    text = data.decode('utf-8', errors='replace')
    if re.search(r'(?:gh[pousr]_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----)', text):
        errors.append(f'Possible credential in index: {name}')
print('\n'.join(errors) if errors else 'PASS: indexed public file boundary (not a complete secret audit)')
sys.exit(bool(errors))
