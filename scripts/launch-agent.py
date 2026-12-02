#!/usr/bin/env python3
"""Install or inspect the current user's Spectral calendar job on macOS."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LABEL = "local.spectral.salary-worker"
sys.path.insert(0,str(ROOT))


def execute(*args, check=True):
    return subprocess.run(["/bin/launchctl",*args],capture_output=True,text=True,check=check)


def settings(label, db_path, log_dir):
    proc_env = {"PATH":"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                "SPECTRAL_DB":str(db_path)}
    if "SPECTRAL_RUNTIME" in os.environ:
        proc_env["SPECTRAL_RUNTIME"] = os.environ["SPECTRAL_RUNTIME"]
    return {
        "Label":label, "ProgramArguments":[str(ROOT/"run.sh"),"worker"],
        "WorkingDirectory":str(ROOT), "EnvironmentVariables":proc_env,
        "RunAtLoad":True,
        # Calendar timers coalesce on wake. The worker applies Europe/Moscow
        # itself; a time-zone change does not shift its business deadlines.
        "StartCalendarInterval":[{"Minute":m} for m in (0,15,30,45)],
        "StandardOutPath":str(log_dir/(label+".out.log")),
        "StandardErrorPath":str(log_dir/(label+".err.log")),
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("install","status","uninstall"))
    parser.add_argument("--db",type=Path,default=ROOT/"var/spectral.sqlite")
    parser.add_argument("--label",default=LABEL)
    args=parser.parse_args()
    if sys.platform!="darwin":
        parser.error("Эта команда работает в macOS. Непосредственный сбор: ./run.sh worker")
    if not re.fullmatch(re.escape(LABEL)+r"(?:\.[a-z0-9-]{1,40})?",args.label):
        parser.error(f"Метка этого проекта должна начинаться с {LABEL}")
    domain=f"gui/{os.getuid()}"
    target=domain+"/"+args.label
    conf=Path.home()/"Library/LaunchAgents"/(args.label+".plist")
    loaded=execute("print",target,check=False)
    if args.command=="status":
        print(loaded.stdout or loaded.stderr.strip())
        if conf.exists():
            config=plistlib.loads(conf.read_bytes())
            db_path=config["EnvironmentVariables"]["SPECTRAL_DB"]
            print("SQLite:",db_path)
            if Path(db_path).is_file():
                from app.schedule import schedule_status
                os.environ["SPECTRAL_DB"]=db_path
                print(json.dumps(schedule_status(),ensure_ascii=False,indent=2))
        return 0 if loaded.returncode==0 else 1
    if conf.exists():
        existing=plistlib.loads(conf.read_bytes())
        if existing.get("ProgramArguments")!=[str(ROOT/"run.sh"),"worker"]:
            raise SystemExit(f"{conf} принадлежит другой копии проекта. Снимите задание из исходного каталога или выберите другую метку.")
    if args.command=="uninstall":
        if loaded.returncode==0 and not conf.exists():
            raise SystemExit("В пользовательском каталоге отсутствует конфигурация этого job.")
        if loaded.returncode==0:execute("bootout",target)
        conf.unlink(missing_ok=True)
        print("LaunchAgent снят.",args.label)
        return 0
    db_path=args.db.expanduser().resolve()
    log_dir=db_path.parent/"logs"
    log_dir.mkdir(parents=True,exist_ok=True)
    conf.parent.mkdir(parents=True,exist_ok=True)
    data=plistlib.dumps(settings(args.label,db_path,log_dir))
    if conf.is_file() and conf.read_bytes()==data and loaded.returncode==0:
        print("LaunchAgent уже загружен.",target)
        return 0
    if loaded.returncode==0:
        raise SystemExit(f"Уже загружена другая конфигурация {target}. Сначала снимите её командой uninstall.")
    with tempfile.NamedTemporaryFile(dir=conf.parent,delete=False) as tmp:
        tmp.write(data)
        temp=tmp.name
    os.replace(temp,conf)
    result=execute("bootstrap",domain,str(conf),check=False)
    if result.returncode:
        raise SystemExit(result.stderr.strip() or f"launchctl bootstrap завершился с кодом {result.returncode}")
    print("LaunchAgent загружен.",target,conf)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
