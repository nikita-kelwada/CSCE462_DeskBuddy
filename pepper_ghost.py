"""CSCE 462 Pepper's Ghost pet display. Pygame; 800x480 HDMI."""
import math
import pygame

WIDTH, HEIGHT = 800, 480
FPS = 60
MIRROR = False  # Press M if text/asymmetric animation looks reversed in reflection.
ROTATE_180 = False  # Press R if the display is mounted upside down.

BLACK = (0, 0, 0)
CYAN = (105, 240, 255)
CYAN_DARK = (18, 94, 120)
PINK = (255, 125, 190)
WHITE = (235, 255, 255)

pygame.init()
screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.FULLSCREEN)
pygame.display.set_caption("Pepper's Ghost Pet")
clock = pygame.time.Clock()
canvas = pygame.Surface((WIDTH, HEIGHT))

expression = "happy"
start_time = pygame.time.get_ticks()
running = True


def add_glow(surface, center, radius, color):
    """Build a soft additive bloom that survives reflection better than blur."""
    glow = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
    for scale, alpha in ((2.0, 10), (1.65, 16), (1.35, 25), (1.12, 42)):
        pygame.draw.circle(
            glow, (*color, alpha), center, int(radius * scale)
        )
    surface.blit(glow, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)


def draw_particle(surface, x, y, radius, color, alpha):
    particle = pygame.Surface((radius * 4, radius * 4), pygame.SRCALPHA)
    pygame.draw.circle(particle, (*color, alpha), (radius * 2, radius * 2), radius)
    surface.blit(particle, (x - radius * 2, y - radius * 2),
                 special_flags=pygame.BLEND_RGBA_ADD)

while running:
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_q):
                running = False
            elif event.key == pygame.K_1:
                expression = "neutral"
            elif event.key == pygame.K_2:
                expression = "happy"
            elif event.key == pygame.K_3:
                expression = "surprised"
            elif event.key == pygame.K_m:
                MIRROR = not MIRROR
            elif event.key == pygame.K_r:
                ROTATE_180 = not ROTATE_180

    t = (pygame.time.get_ticks() - start_time) / 1000
    bob = round(10 * math.sin(t * 1.8))
    sway = round(5 * math.sin(t * 1.1))
    pulse = 1.0 + 0.018 * math.sin(t * 2.4)
    blink = (t % 4.2) < 0.14

    canvas.fill(BLACK)
    cx, cy = WIDTH // 2 + sway, HEIGHT // 2 + bob
    avatar_radius = round(142 * pulse)

    # A faint floor reflection gives the ghost a position in space.
    shadow = pygame.Surface(canvas.get_size(), pygame.SRCALPHA)
    pygame.draw.ellipse(shadow, (35, 190, 220, 28),
                        (cx - 86, cy + 166, 172, 18))
    canvas.blit(shadow, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)

    # Soft light bloom and drifting holographic dust.
    add_glow(canvas, (cx, cy), avatar_radius, CYAN)
    for i in range(9):
        phase = t * (0.25 + i * 0.03) + i * 1.7
        px = cx + int(math.sin(phase) * (155 + i * 4))
        py = cy + int(math.cos(phase * 1.4) * 170)
        draw_particle(canvas, px, py, 1 + i % 2, CYAN, 70)

    # Floating ghost-robot silhouette: open interior keeps the projection airy.
    pygame.draw.ellipse(canvas, (8, 42, 55),
                        (cx - avatar_radius, cy - avatar_radius,
                         avatar_radius * 2, avatar_radius * 2), 3)
    pygame.draw.arc(canvas, CYAN, (cx - avatar_radius, cy - avatar_radius,
                                   avatar_radius * 2, avatar_radius * 2),
                    math.radians(205), math.radians(335), 5)

    # Antenna and small signal node.
    pygame.draw.line(canvas, CYAN, (cx, cy - avatar_radius),
                     (cx, cy - avatar_radius - 30), 4)
    pygame.draw.circle(canvas, PINK, (cx, cy - avatar_radius - 34), 7)
    add_glow(canvas, (cx, cy - avatar_radius - 34), 8, PINK)

    # Expressive eyes with cyan pupils.
    for ex in (cx - 57, cx + 57):
        if blink:
            pygame.draw.line(canvas, CYAN, (ex - 23, cy - 20), (ex + 23, cy - 20), 5)
        else:
            pygame.draw.ellipse(canvas, WHITE, (ex - 23, cy - 47, 46, 62))
            pygame.draw.circle(canvas, CYAN_DARK, (ex, cy - 12), 14)
            pygame.draw.circle(canvas, WHITE, (ex - 4, cy - 17), 4)

    if expression == "happy":
        pygame.draw.arc(canvas, PINK, (cx - 44, cy + 8, 88, 68),
                        math.pi, math.tau, 7)
    elif expression == "neutral":
        pygame.draw.line(canvas, PINK, (cx - 32, cy + 46), (cx + 32, cy + 46), 6)
    else:
        pygame.draw.ellipse(canvas, PINK, (cx - 19, cy + 18, 38, 52), 6)

    # Two small side fins make the silhouette readable at a distance.
    pygame.draw.line(canvas, CYAN, (cx - avatar_radius + 22, cy + 30),
                     (cx - avatar_radius - 16, cy + 53), 4)
    pygame.draw.line(canvas, CYAN, (cx + avatar_radius - 22, cy + 30),
                     (cx + avatar_radius + 16, cy + 53), 4)

    image = canvas
    if MIRROR:
        image = pygame.transform.flip(image, True, False)
    if ROTATE_180:
        image = pygame.transform.rotate(image, 180)

    screen.blit(image, (0, 0))
    pygame.display.flip()
    clock.tick(FPS)

pygame.quit()
