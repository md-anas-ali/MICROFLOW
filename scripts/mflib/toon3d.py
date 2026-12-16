"""Small Blender cartoon kit (works on Blender 4.0, Workbench engine = fast on CPU).
Run: xvfb-run -a blender -b --factory-startup --python work/render.py
In render.py: sys.path.insert(0, os.environ["MF_LIB"]); from toon3d import *
"""
import math
import bpy
from mathutils import Vector


def scene(frames, fps=30, size=(540, 960), bg=(0.45, 0.75, 1.0)):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = "BLENDER_WORKBENCH"
    s.render.resolution_x, s.render.resolution_y = size
    s.render.fps, s.frame_start, s.frame_end = fps, 1, frames
    s.world = bpy.data.worlds.new("w")
    s.world.color = bg
    s.view_settings.view_transform = "Standard"
    d = s.display.shading
    d.light, d.color_type, d.background_type = "FLAT", "MATERIAL", "WORLD"
    d.show_object_outline, d.show_shadows, d.show_cavity = True, True, False
    d.shadow_intensity = 0.35
    s.display.light_direction = (0.4, 0.5, 0.75)
    d.object_outline_color = (0.05, 0.04, 0.08)
    return s


def mat(rgb):
    name = "c%.2f_%.2f_%.2f" % rgb
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1)
    return m


def _done(o, rgb, scale, parent, smooth=True):
    o.scale = scale
    o.data.materials.append(mat(rgb))
    if smooth:
        for p in o.data.polygons:
            p.use_smooth = True
    if parent:
        o.parent = parent
    return o


def ball(pos, rgb, scale=(1, 1, 1), parent=None, low=False):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2 if low else 4, location=pos)
    return _done(bpy.context.object, rgb, scale, parent, smooth=not low)


def box(pos, rgb, scale=(1, 1, 1), parent=None, bevel=0.15):
    bpy.ops.mesh.primitive_cube_add(size=2, location=pos)
    o = _done(bpy.context.object, rgb, scale, parent, smooth=False)
    if bevel:
        o.modifiers.new("b", "BEVEL").width = bevel
    return o


def tube(pos, rgb, radius=0.2, height=1.0, parent=None, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cylinder_add(radius=radius, depth=height, location=pos, rotation=rot, vertices=32)
    return _done(bpy.context.object, rgb, (1, 1, 1), parent, smooth=False)


def empty(pos=(0, 0, 0), parent=None):
    o = bpy.data.objects.new("e", None)
    bpy.context.collection.objects.link(o)
    o.location, o.parent = pos, parent
    return o


def character(pos=(0, 0, 0), body=(0.9, 0.25, 0.2), skin=(1.0, 0.72, 0.5), hair=(0.08, 0.05, 0.04)):
    """Chibi character facing the camera (-Y). Returns parts to animate (child positions are local)."""
    root = empty(pos)
    p = {"root": root}
    p["body"] = ball((0, 0, 1.2), body, (0.6, 0.45, 0.75), root)
    p["head"] = head = empty((0, 0, 2.45), root)
    ball((0, 0, 0), skin, (0.72, 0.68, 0.68), head)
    ball((0, 0.08, 0.22), hair, (0.77, 0.72, 0.58), head)
    for side, k in ((-1, "l"), (1, "r")):
        p["eye_" + k] = ball((side * 0.25, -0.65, 0.0), (0.05, 0.03, 0.05), (0.09, 0.06, 0.13), head)
        p["arm_" + k] = arm = empty((side * 0.55, 0, 1.6), root)
        tube((side * 0.12, 0, -0.38), body, 0.13, 0.75, arm, (0, -side * 0.3, 0))
        ball((side * 0.24, 0, -0.8), skin, (0.16, 0.16, 0.16), arm)
        p["leg_" + k] = leg = empty((side * 0.25, 0, 0.75), root)
        tube((0, 0, -0.35), (0.15, 0.18, 0.35), 0.17, 0.7, leg)
        ball((0, -0.12, -0.72), (0.1, 0.07, 0.06), (0.22, 0.32, 0.14), leg)
    p["mouth"] = ball((0, -0.66, -0.26), (0.35, 0.03, 0.05), (0.17, 0.05, 0.05), head)
    return p


def key(obj, frame, loc=None, rot=None, scale=None):
    for attr, v in (("location", loc), ("rotation_euler", rot), ("scale", scale)):
        if v is not None:
            setattr(obj, attr, v)
            obj.keyframe_insert(attr, frame=frame)


def talk(p, start, end, step=4):
    for i, f in enumerate(range(start, end, step)):
        key(p["mouth"], f, scale=(0.17, 0.05, 0.05 + 0.09 * (i % 3) / 2))
    key(p["mouth"], end, scale=(0.17, 0.05, 0.04))


def camera(pos=(0, -12, 3.2), target=(0, 0, 2.0), lens=50):
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    bpy.context.collection.objects.link(cam)
    cam.data.lens, cam.location = lens, pos
    t = empty(target)
    c = cam.constraints.new("TRACK_TO")
    c.target, c.track_axis, c.up_axis = t, "TRACK_NEGATIVE_Z", "UP_Y"
    bpy.context.scene.camera = cam
    return cam, t


def render(folder, every=1):
    """PNG frames in folder. every=2 renders half the frames (use ffmpeg -framerate 15 ... -r 30)."""
    s = bpy.context.scene
    s.frame_step = every
    s.render.image_settings.file_format = "PNG"
    s.render.filepath = folder.rstrip("/") + "/f_"
    bpy.ops.render.render(animation=True)
