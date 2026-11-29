# Optional Raspberry Pi desktop startup

`deskbuddy.desktop` starts the integrated hardware launcher inside the desktop
session. Review its `Exec` line and replace the account/checkout/log paths with
the actual installation before copying it to `~/.config/autostart/`.

```sh
mkdir -p ~/.config/autostart
cp deploy/autostart/deskbuddy.desktop ~/.config/autostart/
```

The file is a template retained from the robot setup; this repository cleanup
does not install or enable it. Only one controller may own the camera and GPIO.
