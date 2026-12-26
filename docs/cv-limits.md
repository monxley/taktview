# Monocular computer-vision limits

Taktview estimates occupancy, takt, stack-light colour, and 5S change from a single camera. These notes describe physical limits of that setup. They are not measurements from a live plant.

## What a single camera cannot guarantee

- Depth is ambiguous. A person far from the camera can look small, and a nearby object can fill the zone.
- Occlusion hides hands, kits, and stack lights. A blocked ROI looks idle or off.
- Lighting changes, shadows, and 100 Hz mains flicker move pixel values without real motion.
- Camera vibration looks like optical flow unless the median flow is subtracted.
- Overexposed LED cores lose hue. Colour is read from the surrounding halo when the core is saturated white.
- A monocular empty-zone check sees appearance change, not a 3D inventory of the bench.

## Practical operating bounds

- Keep the camera fixed. Recapture empty-zone references after the camera or lighting moves.
- Draw polygons on the work surface, not on distant aisles that only graze the frame.
- Treat spectral takt as a cycle estimate for a repeating motion inside the ROI.
- Confirm stack-light and 5S alerts on the floor before using them as the only stop signal.
- Recording stays off unless an operator enables it. Analytics continue if recording pauses for low disk.

## Flicker and sample rate

If `100 % sample_fps` lands inside the takt band, mains flicker can alias into the recovered cycle. Choose a sample rate that keeps that alias outside `spectral_takt.min_hz` … `max_hz`.
