"""Read-only preflight: configuration/packages/files, never motor or sensor access."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from deskbuddy.config import load_config


def inspect_setup(config_path=None, *, hardware=False, live_camera=False, display=False, sound=False):
    checks=[]
    def add(name, passed, required=True, detail=''):
        checks.append({'name':name,'status':'passed' if passed else 'missing' if required else 'optional',
                       'required':required,'detail':detail})
    try:
        config=load_config(config_path)
        config.validate(hardware)
        add('Configuration',True,detail='Hardware validated' if hardware else 'Simulation configuration validated')
    except (ValueError,TypeError,OSError) as exc:
        add('Configuration',False,detail=str(exc))
        config=None
    for filename in ('web/index.html','web/app.js','web/style.css'):
        add(filename,(ROOT/filename).is_file())
    dependencies={'pygame':display or sound,'cv2':hardware or live_camera,'gpiozero':hardware}
    if config and hardware and config.tap_backend == 'mpu6050':
        dependencies['smbus2'] = True
    if config and hardware and config.tof_backend=='vl53l0x':
        dependencies.update(board=True,adafruit_vl53l0x=True)
    if config and (hardware or live_camera) and config.camera_backend=='picamera2':
        dependencies['picamera2']=True
    for name,required in dependencies.items():
        try:
            found=importlib.util.find_spec(name) is not None
        except (ValueError,ModuleNotFoundError):
            found=False
        add(f'Python package: {name}',found,required,sys.executable)
    if config:
        pack=Path(config.character_pack)
        if not pack.is_absolute():pack=ROOT/pack
        catmega = all((pack/relative).is_file() for relative in (
            'MochiFree/Idle.png','MochiFree/Box3.png','PochiFree/FreeSprites.png','CatUIFree/free.png'))
        add('Character pack',catmega or not config.character_pack,display,
            'Original cat sprite sheets' if catmega else 'Procedural fallback' if not config.character_pack else 'Missing cat sprite sheets')
        for relative in ('assets/cats/MochiFree/Idle.png','assets/cats/CatUIFree/free.png','web/fonts/PixelifySans.ttf'):
            add(relative,(ROOT/relative).is_file())
        if hardware or live_camera:
            for key in ('person_model','yunet_model'):
                if config.vision_backend in ('person','yunet'):
                    model=Path(getattr(config,key))
                    if not model.is_absolute():model=ROOT/model
                    add(f'Vision model: {key}',model.is_file(),config.vision_backend=='person' or key=='yunet_model',str(model))
        add('IR sensor assignments',bool(config.ir_pins),False,
            'Enter confirmed digital IR pins/polarity; empty means no IR obstacle protection')
        if hardware:
            add('Physical commissioning',False,False,'Not checked by this script: wiring, footprint, polarity, wheel direction and stop margin')
    return {'mode':'hardware' if hardware else 'live-camera/mock-wheels' if live_camera else 'simulation',
            'hardware_accessed':False,'ready':all(c['status']!='missing' for c in checks),'checks':checks}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config')
    parser.add_argument('--hardware',action='store_true')
    parser.add_argument('--live-camera',action='store_true')
    parser.add_argument('--display',action='store_true')
    parser.add_argument('--sound',action='store_true')
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    result=inspect_setup(args.config,hardware=args.hardware,live_camera=args.live_camera,display=args.display,sound=args.sound)
    if args.json:
        print(json.dumps(result,indent=2))
    else:
        print(f"Preflight: {result['mode']} (no hardware accessed)")
        for check in result['checks']:
            print(f"{check['status'].upper():8} {check['name']}: {check['detail']}")
    return 0 if result['ready'] else 1


if __name__=='__main__':
    raise SystemExit(main())
