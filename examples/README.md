# Examples

Each script draws its own clips in a temporary folder. Nothing is downloaded, and no footage is needed. Install the package first, then run them from the main folder of this repository.

| File | What it shows |
|---|---|
| `quickstart_qc.py` | Checks a clean clip and one that flashes too fast, from Python |
| `apply_atlas_effect.py` | Runs an effect on one clip, a transition between two clips, and a title |
| `realtor_tour_demo.py` | Joins two room clips into a tour with music and checks it |
| `atlas_shot_plan.py` | Finds techniques for a sentence and prints the safe area of two formats |
| `sample_scene.py` | Draws a short clip of a house at a lake, to try any command with |
| `ci_video_qc.yml` | A GitHub Actions workflow that checks every video of your project |

```bash
python3 examples/quickstart_qc.py
```

Try the commands on the drawn clip:

```bash
python3 examples/sample_scene.py sample.mp4
eyecanndy qc sample.mp4
eyecanndy effect apply vignette sample.mp4 darker.mp4
```
