"""Inspected sprite manifest; no Pygame dependency in the web/API process."""
from dataclasses import dataclass
from .paths import CATS

PRICE = 25
DEFAULT_AVATAR = 'mochi'


@dataclass(frozen=True)
class Avatar:
    id: str
    name: str
    idle: str
    movement: str
    idle_frames: int = 7
    movement_frames: int = 13

    def path(self, kind):
        return CATS / (self.idle if kind == 'idle' else self.movement)


# All supplied shop frames are original 32x32 RGBA cells, in one horizontal row.
# The free default deliberately retains its existing Mochi idle + Siamese approach.
AVATARS = {a.id: a for a in (
    Avatar('mochi', 'Mochi', 'MochiFree/Idle.png', 'Siamese/JumpCatttt.png', 10),
    Avatar('batman', 'Batman', 'avatars/BatmanCatFree/IdleCatt.png', 'avatars/BatmanCatFree/JumpCattt.png'),
    Avatar('black', 'Black', 'avatars/BlackCat/IdleCatb.png', 'avatars/BlackCat/JumpCabt.png'),
    Avatar('brown', 'Brown', 'avatars/Brown/IdleCattt.png', 'avatars/Brown/JumpCatttt.png'),
    Avatar('classical', 'Classical', 'avatars/Classical/IdleCat.png', 'avatars/Classical/JumpCat.png'),
    Avatar('demonic', 'Demonic', 'avatars/DemonicFree/IdleCatd.png', 'avatars/DemonicFree/JumpCatd.png'),
    Avatar('egyptian', 'Egyptian', 'avatars/EgyptCatFree/IdleCatb.png', 'avatars/EgyptCatFree/JumpCabt.png'),
    Avatar('siamese', 'Siamese', 'avatars/Siamese/IdleCattt.png', 'avatars/Siamese/JumpCatttt.png'),
    Avatar('three-color', 'Three Color', 'avatars/ThreeColorFree/IdleCatt.png', 'avatars/ThreeColorFree/JumpCattt.png'),
    Avatar('tiger', 'Tiger', 'avatars/TigerCatFree/IdleCatt.png', 'avatars/TigerCatFree/JumpCattt.png'),
    Avatar('white', 'White', 'avatars/White/IdleCatttt.png', 'avatars/White/JumpCattttt.png'),
    Avatar('christmas', 'Christmas', 'avatars/Xmas/Idle2Cattt.png', 'avatars/Xmas/JumpCatttt.png', 14),
)}


def avatar_for(avatar_id):
    if not isinstance(avatar_id, str) or avatar_id not in AVATARS:
        raise ValueError('Unknown cat avatar.')
    return AVATARS[avatar_id]
