import os
import subprocess
import sys

APPS = [
    'core',
    'accounts',
    'organizations',
    'academics',
    'people',
    'enrollments',
    'billing',
    'api'
]

def run_cmd(cmd):
    print(f">>> {cmd}")
    result = subprocess.run(cmd, shell=True)
    if result.returncode != 0:
        sys.exit(f"Failed: {cmd}")

print("=== CREATING DJANGO APPS ===")
for app in APPS:
    if not os.path.exists(app):
        run_cmd(f"python3 manage.py startapp {app}")

print("\n=== CLEANING JUNK FILES ===")
junk = ['tests.py', 'views.py']
for app in APPS:
    for file in junk:
        path = os.path.join(app, file)
        if os.path.exists(path):
            os.remove(path)
            print(f"Deleted {path}")

# api has no models
api_models = os.path.join('api', 'models.py')
if os.path.exists(api_models):
    os.remove(api_models)
    print(f"Deleted {api_models}")

print("\n=== DONE ===")
print("Next: Add these to INSTALLED_APPS in legend/settings.py:")
print(APPS)