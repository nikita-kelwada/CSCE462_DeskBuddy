"""Pepper's Ghost cat and minimal text overlays. No robot hardware or game systems."""
import argparse
import logging
import math
from pathlib import Path
import random
import signal

import pygame

from catmega_assets import DEFAULT_FPS, DEFAULT_ROOT, load_catmega_assets
from pet_animation import PetAnimationBehavior
from display_overlays import DisplayNotifications, OverlayRenderer
from timer import Countdown

log = logging.getLogger(__name__)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--width', type=int, default=800)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--scale', type=int, default=6, help='Integer nearest-neighbour scale of normalized 64px frames')
    parser.add_argument('--display', type=int, default=0, help='SDL display index; select the attached LED/HDMI screen')
    parser.add_argument('--fullscreen', action='store_true')
    parser.add_argument('--mirror', action='store_true')
    parser.add_argument('--render-fps', type=int, default=30)
    parser.add_argument('--animation-fps', type=float, help='Optional FPS override for all clips')
    parser.add_argument('--inactivity', type=float, default=300, help='Seconds without activity before sleeping')
    parser.add_argument('--focus-seconds', type=float, default=1500, help='Duration used when F starts a demonstration focus session')
    parser.add_argument('--no-night', action='store_true')
    parser.add_argument('--start', choices=('idle','box','sleeping'), default='idle')
    parser.add_argument('--duration', type=float, help='Optional bounded run, seconds')
    parser.add_argument('--screenshot', type=Path, help='Save final cat-only frame')
    parser.add_argument('--scripted', action='store_true', help='Repeatable software check: focus, completion, sleep, wake')
    parser.add_argument('--seed', type=int)
    args = parser.parse_args(argv)
    for name in ('width','height','scale','render_fps','inactivity','focus_seconds'):
        if getattr(args,name) <= 0 or not math.isfinite(getattr(args,name)):
            parser.error(f'{name} must be positive and finite')
    if args.display < 0:
        parser.error('display must be nonnegative')
    for name in ('duration','animation_fps'):
        value = getattr(args,name)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f'{name} must be positive and finite')
    if args.scale*64 > min(args.width,args.height):
        parser.error('scale must fit the 64px animation canvas on the display')
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    running = True
    handlers = {}
    def stop(*_):
        nonlocal running
        running = False
    try:
        pygame.display.init()
        screen = pygame.display.set_mode((args.width,args.height), pygame.FULLSCREEN if args.fullscreen else 0, display=args.display)
        pygame.display.set_caption('Holographic cat — sprite demo')
        rates = None if args.animation_fps is None else dict.fromkeys(DEFAULT_FPS,args.animation_fps)
        assets = load_catmega_assets(args.assets,fps=rates)
        behavior = PetAnimationBehavior(assets.animations,rng=random.Random(args.seed),
                                       inactivity_seconds=args.inactivity,
                                       night_start=None if args.no_night else 22,
                                       night_end=None if args.no_night else 7)
        notifications,overlays,focus_timer = DisplayNotifications(),OverlayRenderer(),Countdown()
        demo_level = 1
        if args.start == 'sleeping':
            behavior.manager.play('sleeping')
            behavior.set_sleeping(True)
        elif args.start == 'box':
            behavior.manager.play('box')
        for sig in (signal.SIGINT,signal.SIGTERM):
            handlers[sig] = signal.signal(sig,stop)
        print('Cat with focus countdown and temporary XP/level text. No control buttons on the pet screen.',flush=True)
        print('F: start/stop focus | T/H: show +20/+15 XP | L: level-up preview | C: focus done | S: sleep/wake | A: activity | Space: pause animations only | M: mirror | Q/Esc: quit',flush=True)
        clock = pygame.time.Clock()
        elapsed = 0.0
        completed = set()
        previous_mode = behavior.mode
        while running:
            dt = clock.tick(args.render_fps)/1000.0
            elapsed += dt
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_ESCAPE,pygame.K_q):
                        running = False
                    elif event.key == pygame.K_f:
                        behavior.set_focus(not behavior.focus_active)
                        if behavior.focus_active:focus_timer.start(args.focus_seconds,elapsed)
                        else:focus_timer.cancel()
                    elif event.key in (pygame.K_t,pygame.K_h):
                        notifications.earned_xp(20 if event.key == pygame.K_t else 15,now=elapsed)
                    elif event.key == pygame.K_l:
                        demo_level += 1
                        notifications.level_up(demo_level,now=elapsed)
                    elif event.key == pygame.K_c:
                        focus_timer.cancel()
                        behavior.completion('focus')
                    elif event.key == pygame.K_s:
                        behavior.set_sleeping(behavior.animation_name != 'sleeping')
                    elif event.key == pygame.K_a:
                        behavior.set_sleeping(None)
                        behavior.activity()
                    elif event.key == pygame.K_SPACE:
                        behavior.paused = not behavior.paused
                    elif event.key == pygame.K_m:
                        args.mirror = not args.mirror
            if args.scripted:
                for index,(at,action) in enumerate(((.4,'focus'),(.9,'xp'),(1.4,'level'),(2,'complete'),(5.5,'sleep'),(8,'wake'))):
                    if elapsed >= at and index not in completed:
                        if action == 'focus':
                            behavior.set_focus(True)
                            focus_timer.start(args.focus_seconds,elapsed)
                        elif action == 'xp':notifications.earned_xp(20,now=elapsed)
                        elif action == 'level':notifications.level_up(2,now=elapsed)
                        elif action == 'complete':
                            focus_timer.cancel()
                            behavior.completion('focus')
                        elif action == 'sleep':behavior.set_sleeping(True)
                        else:behavior.set_sleeping(False)
                        completed.add(index)
            if behavior.focus_active and focus_timer.expired(elapsed):
                focus_timer.cancel()
                behavior.completion('focus')
            behavior.update(dt,hour=12 if args.no_night or args.scripted else None)
            if behavior.mode != previous_mode:
                log.info('Mode: %s',behavior.mode)
                previous_mode = behavior.mode
            screen.fill((0,0,0))
            cat_rect = behavior.draw(screen,scale=args.scale)
            overlays.draw(screen,notifications,now=elapsed,cat_rect=cat_rect,
                          focus_active=behavior.focus_active,remaining=focus_timer.remaining(elapsed))
            if args.mirror:
                # Reflect the complete canvas so text reads correctly in the acrylic.
                screen.blit(pygame.transform.flip(screen,True,False),(0,0))
            pygame.display.flip()
            if args.duration is not None and elapsed >= args.duration:
                break
        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True,exist_ok=True)
            pygame.image.save(screen,str(args.screenshot))
        return 0
    finally:
        for sig,handler in handlers.items():
            signal.signal(sig,handler)
        pygame.quit()


if __name__ == '__main__':
    raise SystemExit(main())
