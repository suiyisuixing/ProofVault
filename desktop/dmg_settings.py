"""Finder layout in points for the supplied 2x ProofVault background."""

format = "UDZO"
filesystem = "HFS+"
files = [defines["app"]]
symlinks = {"Applications": "/Applications"}
icon = defines["icon"]
background = defines["background"]
# Leave room for Finder's title, path and status bars below the 420-point artwork.
window_rect = ((100, 150), (660, 510))
icon_locations = {"ProofVault.app": (180, 210), "Applications": (480, 210)}
icon_size = 88
text_size = 13
