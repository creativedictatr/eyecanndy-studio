# Eyecanndy 227-Technique Catalog Reference

Generated deterministically from `atlas/techniques.json` (`227` techniques across `8` families).
Use `eyecanndy atlas show <id>` for exact definitions, full shooting/editing notes, source URLs, and copy-paste recipes, or `eyecanndy effect apply <id>` for any row marked `ffmpeg:*`.

**Summary:** 227 entries | 83 FFmpeg routes | 160 Web CSS/SVG mechanisms | 37 Kinetik mappings | 64 safety risk notes.

## VFX/compositing (40)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| double-exposure | Double Exposure | none | ffmpeg:dual | Two image layers with mix-blend-mode: screen; the upper one's opacity follows… | - |
| masking | Masking | transition | ffmpeg:dual | CSS mask-image or clip-path reveals a second layer inside a shape; the shape … | - |
| duplication | Duplication | hook | ffmpeg:single | Several copies of an element with staggered animation delays. [kinetik:stagger] | - |
| morphing | Morphing | transition | - | SVG path morph (same number of points) or a FLIP shape transition between two… | - |
| transformation | Transformation | payoff | - | Element swaps form at a scroll point through a morph or crossfade. | - |
| slit-scan | Slit-scan | none | ffmpeg:single | Canvas drawing of an image column by column with per-column time offsets from… | yes |
| kaleidoscope | Kaleidoscope | none | ffmpeg:single | Rotated mirrored copies of an image (scale(-1,1)) arranged around a centre; r… | yes |
| droste | Droste Effect | loop | ffmpeg:single | Nested copies of a frame element, each scaled by the same factor. | yes |
| photogrammetry | Photogrammetry | none | - | A WebGL viewer of the scan whose camera follows scroll; it needs a 3D library… | - |
| scale-shift | Scale Shift | hook | - | One element scales out of proportion with its siblings on scroll. | - |
| levitation | Levitation | hook | - | A gentle up-and-down float (translateY loop) with a shadow that scales. | yes |
| void | Void | none | - | A plain full-bleed background behind a single element. | - |
| floating-ui | Floating UI | none | - | Real DOM cards that animate in with stagger as the section enters. [kinetik:stagger] | - |
| digital-gesture | Digital Gesture | transition | - | The page responds to real swipe or drag gestures with the same motion. [kinetik:magnetic] | - |
| generative | Generative AI Imagery | none | - | Generation happens in a model; a page can only show its results. | yes |
| architexture | Architexture | hook | - | Animated SVG or video masked into the shape of a building photo. | - |
| anthropomorphism | Anthropomorphism | hook | - | Cursor-following eyes on an object illustration. [kinetik:magnetic] | - |
| x-ray | X-Ray | payoff | ffmpeg:single | A pointer-following circular mask reveals an 'inside' image layer. [kinetik:spotlight] | - |
| distortion | Distortion | none | ffmpeg:single | SVG feTurbulence + feDisplacementMap whose scale follows pointer or scroll ve… | yes |
| mixed-media | Mixed Media | none | - | Photos with hand-drawn SVG strokes that draw in on scroll. [kinetik:draw] | - |
| animation-2d | 2D Animation | none | - | SVG/CSS animated illustrations; line drawing via stroke-dashoffset. [kinetik:draw] | - |
| animation-3d | 3D Animation | none | - | A WebGL scene, which needs a 3D library such as Three.js, or a pre-rendered s… | - |
| painterly | Painterly Animation | none | - | Paper and stroke textures layered over images with a slow reveal. | - |
| scribble | Scribble / Doodle | none | - | SVG strokes that draw in on scroll (stroke-dashoffset) with a slight jitter. [kinetik:draw] | - |
| rotoscope | Rotoscope | none | - | Frame-by-frame traced animation is footage; nothing to drive with input beyon… | - |
| kinetic-typography | Kinetic Typography | hook | - | Words split into spans that reveal, scale or stagger as the section scrolls i… [kinetik:split] | - |
| diegetic-typography | Diegetic Typography | none | - | Text positioned inside a photo with perspective transforms and parallax. [kinetik:parallax] | - |
| title-card | Title Card | none | ffmpeg:generator | A full-viewport sticky section holding one title. [kinetik:split] | - |
| typography | Typography (General) | none | - | Styled HTML text (readable without JS) that animates in. [kinetik:split] | - |
| video-game | Video Game Look | none | - | HUD-style overlays and keyboard/pointer-controlled sprite movement. | - |
| magical-realism | Magical Realism | none | - | A storytelling choice; any web version would be a single effect from another … | - |
| parallax | Parallax | none | - | Scroll moves each layer by its own factor of the distance to the viewport cen… [kinetik:parallax] | yes |
| tiny-planet | Tiny Planet | hook | ffmpeg:single | A pre-rendered square video, or a canvas that maps an equirectangular image t… | yes |
| nerf | NeRF (Neural Radiance Field) | payoff | - | A pre-rendered fly-through video scrubbed by scroll (video.currentTime), sinc… | yes |
| chroma-key | Chroma Key | none | ffmpeg:dual | Not live keying; a pre-keyed WebM/PNG with alpha layered over a background el… | - |
| creator-cutout-over-broll | Creator Cut-Out over B-Roll | none | ffmpeg:dual | A fixed-position cut-out video or image layered over a full-bleed background … | - |
| squash-and-stretch | Squash and Stretch | hook | - | Animate CSS transform: scaleX(1.18) scaleY(0.84) at 40% of a 300 ms @keyframe… | - |
| anticipation | Anticipation | transition | - | Use a CSS cubic-bezier(0.6, -0.28, 0.74, 0.05) easing curve or a 100 ms backw… | - |
| follow-through | Follow Through and Overlapping Action | transition | - | Assign staggered CSS transition-delay increments of 40 ms across nested child… [kinetik:stagger] | - |
| smear-frame | Smear Frame | transition | - | Apply a 40 ms transform: scaleX(1.7) skewX(-10deg) keyframe mid-flight during… | - |

## camera move (33)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| pan | Pan | none | ffmpeg:single | Vertical scroll drives translateX of a wide horizontal track inside a sticky … | yes |
| yo-yo-pan | Yo-yo Pan | payoff | - | Pointer or button triggers a translateX out to a side panel and an eased retu… | yes |
| whip-pan | Whip Pan | transition | - | Element entry or scroll velocity drives a fast translateX with a short skewX/… | yes |
| tilt | Tilt | none | ffmpeg:single | Scroll position moves a tall image inside a fixed frame (object-position or t… | - |
| pedestal | Pedestal | none | - | Scroll moves foreground and background layers vertically at different rates (… [kinetik:parallax] | - |
| dolly | Dolly | none | - | Scroll scales a layered scene with the foreground growing faster than the bac… [kinetik:parallax] | - |
| infinite-dolly | Infinite Dolly | loop | - | Scroll scales nested, repeating layers; each layer that grows past the viewpo… | yes |
| dolly-zoom | Dolly Zoom | payoff | - | Two layers: scroll scales the background while the foreground subject keeps s… | yes |
| double-dolly | Double Dolly | none | - | A sticky subject card stays fixed while the background layer scrolls past beh… | - |
| tracking | Tracking Shot | none | - | A sticky subject element holds while scroll moves the environment layers behi… [kinetik:parallax] | - |
| trucking | Trucking Shot | none | - | Vertical scroll converted to horizontal travel of a layered scene, near layer… [kinetik:parallax] | - |
| arc | Arc Shot | payoff | - | Pointer x (or scroll) scrubs a pre-rendered turntable image sequence of the s… | yes |
| lazy-susan | Lazy Susan | loop | - | Pointer x scrubs a turntable image sequence (product spin) or rotates a ring … [kinetik:tilt] | yes |
| camera-roll | Camera Roll | transition | ffmpeg:single | Scroll velocity drives a rotateZ of the section that eases back to 0 at rest. | yes |
| handheld | Handheld | none | ffmpeg:single | Shake with no input drive costs attention and triggers vestibular discomfort;… | yes |
| steadicam | Steadicam | none | - | Same as tracking: sticky subject over smoothly scrolling environment layers. [kinetik:parallax] | - |
| crane | Crane / Technocrane | payoff | - | Scroll drives combined translateY and scale on a layered scene (rise plus pul… [kinetik:parallax] | yes |
| snorricam | Snorricam | none | - | Subject image stays fixed while pointer or scroll rotates and shifts the back… | yes |
| rig-mount | Rig-Mounted Camera | none | - | Foreground object fixed (position: sticky) while the backdrop translates or r… | yes |
| locked-on | Locked-On (Tracked) | none | - | Pointer moves the background while the subject stays at the cursor or centre … | yes |
| static-shot | Static Shot | none | - | No motion: the honest web version is a still, well-composed section. | - |
| bolt-cam | Bolt Cam | hook | - | The look depends on real high-speed footage; a DOM imitation reads as an ordi… | yes |
| fpv-drone | FPV Drone | hook | - | Scroll drives a forward scale-through of nested layers, each layer passing th… | yes |
| aerial | Aerial | none | - | Scroll-scrubbed aerial video or image sequence (frame index from scroll). | yes |
| hyperlapse | Hyperlapse | transition | ffmpeg:single | Scroll position picks the frame of an image sequence (scroll-scrubbed frames). | yes |
| wandering | Wandering Shot | none | - | Scroll moves a viewport across a large canvas of details, pausing (sticky bea… | - |
| pass-through | Pass Through | transition | - | Scroll scales up an aperture (clip-path) in the foreground until the next sec… | - |
| omnidirectional | 360 Camera | none | ffmpeg:single | Pointer drag rotates a panorama (background-position or a CSS 3D cube). | yes |
| conveyor | Conveyor | loop | - | Endless horizontal ticker of items whose speed rises with scroll velocity. [kinetik:marquee] | - |
| falling | Falling / Flying | hook | - | Scroll drives translateY of the subject relative to a fast-moving background … [kinetik:parallax] | yes |
| long-take | Long Take | none | - | A property of how the footage was shot, not something added in a page. | yes |
| ken-burns | Ken Burns Effect | none | ffmpeg:single | A CSS transform transition (scale 1 to 1.15 plus a small translate) over 6-8 … [kinetik:parallax] | - |
| walk-and-talk | Walk and Talk | none | - | A staging and camera choice at the shoot; no page mechanism. | yes |

## composition (36)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| central-framing | Central Framing | none | - | Centred grid layout; the visual idea is layout, not motion. | - |
| close-up | Close-Up | none | - | Framing choice inside the footage; there is no input mapping beyond showing t… | - |
| extreme-close-up | Extreme Close-Up | hook | - | Framing choice inside the footage. | - |
| medium-close-up | Medium Close-Up | none | - | Framing choice inside the footage. | - |
| wide-shot | Wide Shot | none | - | Framing choice inside the footage. | - |
| extreme-wide | Extreme Wide Shot | none | - | Framing choice inside the footage. | - |
| high-angle | High Angle | none | - | Camera angle inside the footage. | - |
| low-angle | Low Angle | none | - | Camera angle inside the footage. | - |
| trunk-shot | Trunk Shot | none | - | Specific physical vantage point. | - |
| worms-eye | Worm's-Eye View | none | - | Camera angle inside the footage. | - |
| overhead | Overhead / Bird's-Eye | none | - | A flat, top-down layout whose items move on a 2D plane with scroll (map-like … | - |
| ground-level | Ground Level | none | - | Camera height inside the footage. | - |
| dutch-angle | Dutch Angle | none | ffmpeg:single | A static transform: rotate(-8deg) on a section (no motion needed). | - |
| profile-shot | Profile Shot | none | - | Framing choice inside the footage. | - |
| over-the-shoulder | Over the Shoulder | none | - | Framing choice inside the footage. | - |
| two-shot | Two Shot | none | - | Framing choice inside the footage. | - |
| tableau | Tableau | none | - | A composed still frame; the honest web version is a still layout. | - |
| first-person | First-Person POV | none | - | Pointer moves the view slightly (look-around) over a wide image. | yes |
| object-pov | Object POV | hook | - | Vantage point inside the footage. | - |
| voyeur | Voyeur | none | - | Vantage point inside the footage. | - |
| reflection | Reflection / Mirror Shot | none | - | A mirrored copy of an element (scaleY(-1)) with a gradient mask, or a glass p… | - |
| inset-frame | Inset Frame (Shadow Box) | none | ffmpeg:single | Scroll changes the inset's size: a clip-path inset() opening from a small box… | - |
| fourth-wall | Fourth Wall Break | hook | - | An element reacts to the reader (looks at the cursor, comments on scrolling). | - |
| lens-play | Lens Play | none | - | The idea depends on a physical lens; a page has none to touch. | - |
| epiphany | Epiphany Shot | payoff | - | A narrative beat inside the footage. | - |
| ratio-switch | Aspect Ratio Switch | payoff | ffmpeg:single | clip-path inset() of a sticky section widens or narrows with scroll. [kinetik:progress] | - |
| interview | Interview | none | - | A recording format; a page shows the clip and a transcript. | - |
| product-shot | Product Shot | payoff | - | Pointer- or scroll-scrubbed turntable image sequence of the product. | - |
| video-portrait | Video Portrait | none | - | A looping portrait clip in a sticky frame with the caption scrolling past. | - |
| behind-the-scenes | Behind the Scenes | payoff | - | A before/after slider (pointer x moves the split between raw and final). | - |
| reaction-shot | Reaction Shot | payoff | - | An edit choice between clips, not a visual effect. | - |
| shot-reverse-shot | Shot / Reverse Shot | none | - | Coverage pattern across many shots; no single page mechanism. | - |
| 180-degree-rule | 180-Degree Rule | none | ffmpeg:single | A staging rule for camera placement; nothing to animate on a page. | yes |
| label-callout-box | Label Callout Box | none | ffmpeg:single | An absolutely positioned span with a solid background colour and padding over… | - |
| rule-of-thirds | Rule of Thirds | none | ffmpeg:single | Use CSS Grid with 3 equal columns and rows plus object-position: 33% 33% to a… | - |
| lead-room | Lead Room | none | ffmpeg:single | Shift a portrait crop with CSS object-position: 70% 50% so empty space opens … | - |

## edit/transition (34)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| match-cut | Match Cut | transition | - | Shared-element transition: one element morphs position and size into its coun… | - |
| match-motion | Match Motion | transition | - | Section transitions continue the scroll direction (translateX continues acros… | - |
| seamless-transition | Seamless Transition | transition | - | A full-screen element wipes across while the section underneath swaps (clip-p… | - |
| whip-transition | Whip Transition | transition | ffmpeg:dual | Horizontal slide of sections with a brief skew/blur during the motion. | yes |
| wipe | Wipe | transition | ffmpeg:dual | clip-path (inset, circle or polygon) animates from 0 to full to reveal the ne… | - |
| arc-transition | Arc Transition | transition | - | Depends on two pieces of real orbiting footage. | yes |
| roll-transition | Roll Transition | transition | - | Section rotates (rotateZ) out while the next rotates in on scroll. | yes |
| screen-transition | Screen Transition | transition | - | A device mockup scales up with scroll until its screen fills the viewport and… | - |
| infinite-transition | Infinite Transition | loop | - | Sections hand off endlessly: last section transitions into the first. | - |
| set-transition | Set Transition | transition | - | Layered set pieces translate away on scroll to reveal a different layout behi… | - |
| object-portal | Object Portal | transition | - | A clip-path in the shape of the object grows with scroll until the next secti… | - |
| jump-cut | Jump Cut | none | ffmpeg:single | Scroll steps an element through discrete positions or states with no easing b… | - |
| cut-in | Cut-In | none | - | Section zooms to a detail on scroll (scale and transform-origin on the detail… | - |
| quick-cuts | Quick Cuts | hook | - | Rapid image swapping on a page without input is flicker; a reader cannot pace… | yes |
| flash-cut | Flash Cut | hook | - | Flashing images on a page fail the photosensitivity rule unless limited and o… | yes |
| cross-dissolve | Cross Dissolve | transition | ffmpeg:dual | Two stacked layers crossfade opacity with scroll position. | - |
| match-split | Match Split | transition | ffmpeg:dual | Two halves of different images placed in one frame; pointer x moves the seam. | - |
| split-screen | Split Screen | none | ffmpeg:dual | CSS grid of panels whose sizes shift with scroll. | - |
| screen-in-screen | Screen in Screen | none | ffmpeg:dual | A video or image inset that docks to a corner on scroll (position: sticky). | - |
| collage | Collage Edit | none | - | Absolutely positioned cut-outs that drift at different speeds on scroll. [kinetik:parallax] | - |
| archival | Archival Footage | none | - | The value is the authentic old footage itself; there is nothing to imitate wi… | - |
| transition | Transition (general) | transition | - | Not one mechanism: resolve to a specific transition entry first. | yes |
| smash-cut | Smash Cut | hook | ffmpeg:dual | An edit between two pieces of footage; on a page it is just swapping one clip… | yes |
| j-cut | J-Cut | transition | - | Needs a timeline with separate audio and picture tracks; a page does not edit… | - |
| l-cut | L-Cut | transition | - | Needs a timeline with separate audio and picture tracks; a page does not edit… | - |
| cross-cutting | Cross-Cutting | payoff | - | An editing structure across many shots, not a single visual mechanism. | - |
| cutaway | Cutaway | transition | - | An edit choice between clips; on a page it would be swapping media, not an ef… | - |
| cutting-on-action | Cutting on Action | transition | - | Depends on matching motion in two pieces of footage; no page mechanism stands… | - |
| axial-cut | Axial Cut | hook | ffmpeg:single | A cut between two framings; on a page the closest stand-in is swapping media,… | - |
| eyeline-match | Eyeline Match | transition | - | Relies on two pieces of footage joined in the edit; no page mechanism. | - |
| kuleshov-effect | Kuleshov Effect | payoff | - | Meaning built from the order of two clips; no visual mechanism. | - |
| supercut | Supercut | hook | - | A sequence of many clips; on a page it is a playlist, not an effect. | yes |
| mickey-mousing | Mickey Mousing | none | - | Timing of footage to audio; a page can sync CSS to audio only with JavaScript… | - |
| one-word-captions | One-Word Captions | none | ffmpeg:single | A caption element whose text is swapped to the current word on the media elem… [kinetik:stagger] | yes |

## grade/texture (23)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| color-shift | Color Shift | none | ffmpeg:single | Scroll progress interpolates a CSS filter: hue-rotate() or background colour … | - |
| inversion | Inversion | none | ffmpeg:single | filter: invert(1) applied to a section or under the cursor via mix-blend-mode… | yes |
| night-vision | Night Vision | none | ffmpeg:single | A green-tinted filter (grayscale + sepia + hue-rotate) with an animated SVG n… | - |
| thermal | Thermal | none | ffmpeg:single | SVG feComponentTransfer table mapping luminance to a heat gradient. | - |
| haze | Haze / Soft Diffusion | none | ffmpeg:single | A blurred duplicate layer with mix-blend-mode: screen and reduced opacity. | - |
| vignette | Vignette | none | ffmpeg:single | radial-gradient overlay on a section, optionally tightening with scroll. [kinetik:spotlight] | - |
| glitch | Glitch | transition | ffmpeg:single | Short clip-path slices and offset text-shadow colour channels on hover; disab… [kinetik:scramble] | yes |
| datamosh | Datamosh | transition | - | The effect lives in a video codec's motion vectors; DOM has nothing equivalen… | yes |
| vintage-found-footage | Vintage / Found Footage | none | ffmpeg:single | Grain and scanline overlays (repeating-linear-gradient), a timestamp font and… | - |
| pixel-art | Pixel Art | none | ffmpeg:single | image-rendering: pixelated on a downscaled canvas; pixel size can track scrol… | - |
| dreamcore | Dreamcore | none | - | Slow-moving soft gradients and empty space; low-contrast palette. | - |
| weirdcore | Weirdcore | none | - | Mostly an image-making style; a page can echo it with type but has no motion … | - |
| dystopian | Dystopian | none | - | A genre and look, not a motion technique. | - |
| maximalism | Maximalism | none | - | Dense layered collage of shapes and patterns, kept static or slow for readabi… | - |
| altered-state | Altered State | none | ffmpeg:single | Unprompted warping and swaying on a page is disorienting; keep it to video. | yes |
| stylistic-suck | Stylistic Suck | none | - | An attitude, not a motion technique. | yes |
| damaged-film | Damaged Film | none | ffmpeg:single | A looping transparent dust-and-scratch overlay (PNG sequence or CSS backgroun… | yes |
| day-for-night | Day for Night | none | ffmpeg:single | A CSS filter on the media: brightness(0.5) saturate(0.45) plus a blue multipl… | - |
| bleach-bypass | Bleach Bypass | none | ffmpeg:single | A CSS filter on the media: contrast(1.35) saturate(0.45). | - |
| splash-of-color | Splash of Color | hook | - | Two stacked copies of the media: the top one grayscale(1) with a CSS mask tha… | - |
| cross-processing | Cross Processing | none | ffmpeg:single | Apply an SVG feComponentTransfer per-channel lookup curve or CSS filter: cont… | - |
| duotone | Duotone | none | ffmpeg:single | Combine CSS filter: grayscale(1) contrast(1.2) on an image with two layered c… | - |
| dodging-and-burning | Dodging and Burning | none | ffmpeg:single | Overlay a soft radial-gradient mask using CSS mix-blend-mode: soft-light that… [kinetik:spotlight] | - |

## lens/optics (21)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| zoom | Zoom | none | ffmpeg:single | Scroll drives transform: scale() on one image or section from 1 to N, with no… | - |
| crash-zoom | Crash Zoom | hook | ffmpeg:single | Element enters view and scales from 1 to ~2.5 within 150 ms with a short blur… | yes |
| slow-zoom | Slow Zoom | none | ffmpeg:single | Scroll progress through a long sticky section maps to scale 1.0-1.15 on a her… | - |
| super-zoom | Super Zoom | payoff | - | Scroll scales nested images about a shared centre; each layer fades in as its… | yes |
| infinite-zoom | Infinite Zoom | loop | - | Scroll scales recursively nested layers; at a factor threshold the outer laye… | yes |
| yo-yo-zoom | Yo-yo Zoom | none | ffmpeg:single | Beat or click triggers a scale pulse (1 -> 1.2 -> 1) with a spring ease. | yes |
| fisheye | Fisheye | none | ffmpeg:single | SVG feDisplacementMap with a radial map applied to an image on hover or scrol… | - |
| ultra-wide | Ultra Wide | none | - | Depth exaggeration comes from optics at capture; a page cannot widen a photo … | - |
| probe-lens | Probe Lens | hook | - | The look depends on a physical vantage point inside a small space; nothing to… | - |
| split-diopter | Split Diopter | none | ffmpeg:single | Two side-by-side layers, one with filter: blur(); the blurred side swaps on p… | - |
| tilt-shift | Tilt Shift | none | ffmpeg:single | Image with CSS mask-image linear gradient over a blurred copy, leaving a shar… | - |
| shallow-focus | Shallow Focus | none | - | Background layer with filter: blur() behind a sharp foreground element; blur … | - |
| rack-focus | Rack Focus | none | - | Two sibling elements swap filter: blur() values when scroll passes a threshol… | - |
| focal-shift | Focal Shift | none | - | Dim and blur siblings while the active element brightens, driven by scroll po… [kinetik:spotlight] | - |
| magnification | Magnification | payoff | ffmpeg:single | Pointer-following circle showing a 2x background-position copy of the image (… | - |
| halation | Halation | none | ffmpeg:single | A blurred, red-tinted copy of the image layered with mix-blend-mode: screen. | - |
| bokeh | Bokeh | none | - | Absolutely positioned soft circles (border-radius 50%, filter: blur(6-12px), … | - |
| deep-focus | Deep Focus | none | - | An optical property of the capture; a page cannot recover sharpness that was … | - |
| telephoto-compression | Telephoto Compression | none | - | Comes from camera distance at capture; a page cannot change perspective. | - |
| zoom-burst | Zoom Burst | transition | ffmpeg:single | Stacked copies of an image scaled 1.0-1.3 at decreasing opacity, animated out… | yes |
| focus-stacking | Focus Stacking | none | - | Requires optically merging multiple physical focus-bracketed camera captures;… | - |

## practical/in-camera (23)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| hard-light | Hard Light | none | - | Hard-edged CSS shadows (no blur) whose offset follows the pointer (moving lig… | - |
| spotlight | Spotlight | none | ffmpeg:single | A radial-gradient mask with a hard edge that follows the pointer over a dark … [kinetik:spotlight] | - |
| silhouette | Silhouette | none | ffmpeg:single | Black shape over a bright gradient background. | - |
| light-flash | Light Flash | transition | - | Screen flashes are a photosensitivity risk on a page; a single slow fade to w… | yes |
| strobe | Strobe | none | - | Flicker on a web page is a WCAG photosensitivity failure; do not build it. | yes |
| underwater | Underwater | none | - | Caustic-light animated overlay (SVG turbulence) with a blue tint. | yes |
| projections | Projections | none | - | An image layer clipped to a shape with mix-blend-mode: multiply over a photo … | yes |
| diorama | Diorama | none | - | Stacked layers that separate in depth with scroll (perspective + translateZ). [kinetik:parallax] | - |
| stop-motion | Stop Motion | none | ffmpeg:single | A frame sequence advanced by scroll steps (one frame per scroll unit). | - |
| pixilation | Pixilation | none | - | Frame sequence of poses advanced by scroll. | - |
| zoetrope | Zoetrope | loop | - | A sprite strip stepped with steps() as it rotates. | yes |
| wigglegram | Wigglegram | loop | ffmpeg:single | Pointer x switches between aligned views (manual wiggle) rather than automati… [kinetik:tilt] | yes |
| choreo | Choreography | none | - | Movement performed by people; nothing to drive with input beyond playing the … | - |
| cast-shadow | Cast Shadow | payoff | - | A blurred, offset copy of an element (CSS filter drop-shadow or a skewed dupl… | - |
| phenakistiscope | Phenakistiscope | loop | - | A circular sprite rotated by an @keyframes transform: rotate(360deg) animatio… | yes |
| low-key-lighting | Low-Key Lighting | none | ffmpeg:single | A lighting setup on set; a page can only darken media, which is a grade, not … | - |
| high-key-lighting | High-Key Lighting | none | ffmpeg:single | A lighting setup on set; brightening media in a page is a grade, not this. | - |
| light-painting | Light Painting | payoff | ffmpeg:single | A canvas that draws the pointer path with additive blending and slowly fading… [kinetik:draw] | yes |
| three-point-lighting | Three-Point Lighting | none | - | Relies on 3 physical lamps hitting a 3D face and background at distinct angle… | - |
| rembrandt-lighting | Rembrandt Lighting | none | - | Depends on a physical nose shadow joining the cheek shadow to trap a bright t… | - |
| butterfly-lighting | Butterfly Lighting | none | - | Created by an overhead lamp casting a symmetrical shadow beneath a physical n… | - |
| bisexual-lighting | Bisexual Lighting | none | ffmpeg:single | Layer two radial-gradient overlays in #ff2a85 and #2b59ff over a portrait con… | - |
| catch-light | Catch Light | none | - | It is an optical reflection of a physical light source on a curved wet cornea… | - |

## speed/time (17)

| id | name | role | exec | web / kinetik | risk |
|---|---|---|---|---|---|
| slow-motion | Slow Motion | none | ffmpeg:single | Scroll position scrubs a video's currentTime slowly (fine scrub over a long s… | - |
| fast-motion | Fast Motion | none | ffmpeg:single | Fast playback without input gives the reader nothing to control; use timelaps… | - |
| timelapse | Timelapse | transition | ffmpeg:single | Scroll scrubs an image sequence (frame index from scroll progress). | yes |
| time-slice | Time Slice | none | - | Pointer x selects which frame each strip shows (time slider). | - |
| speed-ramp | Speed Ramp | payoff | ffmpeg:single | Scroll velocity maps to playback rate of a scrubbed video, or eases an animat… [kinetik:marquee] | - |
| freeze-frame | Freeze Frame | payoff | ffmpeg:single | Animation pauses at a scroll point (sticky hold) while text annotations appea… | - |
| reverse-motion | Reverse Motion | hook | ffmpeg:single | Scrolling up scrubs a sequence backward (scroll-bound currentTime). | - |
| boomerang | Boomerang | loop | ffmpeg:single | A short animation with animation-direction: alternate, paused under reduced m… | - |
| step-print | Step Printing | none | ffmpeg:single | A smeared stutter driven by time alone is just a slow frame rate on a page; u… | - |
| low-frame-rate | Low Frame Rate | none | ffmpeg:single | Quantise an animation's progress to steps (steps() timing function or roundin… | - |
| stutter | Stutter | none | ffmpeg:single | Unprompted jitter on a page reads as broken and is tiring; keep it to video. | yes |
| echo-print | Echo Print | none | ffmpeg:single | Pointer trail: several delayed copies of an element follow the cursor with fa… | - |
| motion-blur | Motion Blur | none | ffmpeg:single | SVG feGaussianBlur with a horizontal stdDeviation tied to scroll velocity, on… | - |
| bullet-time | Bullet Time | payoff | - | Pointer x or scroll scrubs a frame sequence shot around a frozen subject. | yes |
| cinemagraph | Cinemagraph | loop | - | A still image with a small looping video or CSS animation in one masked area,… | - |
| infinite-loop | Infinite Loop | loop | ffmpeg:single | A looping animation that can be paused; under reduced motion show one frame. [kinetik:marquee] | - |
| photo-sequence | Photographic Sequence | none | - | Scroll-driven slideshow of stills (one per viewport) with a shutter-flash sty… | yes |
