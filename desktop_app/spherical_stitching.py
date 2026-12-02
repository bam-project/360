"""SIFT camera alignment and spherical composition, independent of storage and Streamlit."""

from math import degrees, isfinite
from statistics import median

import cv2
import numpy as np

WORK_PIXELS = 600_000
SEAM_PIXELS = 100_000
MAX_OUTPUT_PIXELS = 16_000_000
CONNECTION_CONFIDENCE = 0.7


# Read one source picture without retaining the full capture set in memory.
def read_image(path):
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f"Cannot read image: {path.name}")
    return image


# Extract SIFT features and record each image's scale and original dimensions.
def find_features(paths):
    finder = cv2.SIFT_create(nfeatures=4000)
    features, sizes, scales = [], [], []
    for index, path in enumerate(paths):
        image = read_image(path)
        height, width = image.shape[:2]
        scale = min(1.0, np.sqrt(WORK_PIXELS / (width * height)))
        small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        feature = cv2.detail.computeImageFeatures2(finder, small)
        feature.img_idx = index
        features.append(feature)
        sizes.append((width, height))
        scales.append(scale)
    return features, sizes, scales


# Match every pair, including the first and last views and overlaps between tilt rows.
def match_features(features, ratio):
    # OpenCV's matcher tests distance1 < (1 - match_conf) * distance2.
    matcher = cv2.detail.BestOf2NearestMatcher_create(False, 1.0 - ratio)
    try:
        matches = matcher.apply2(features)
        for match in matches:
            # OpenCV suppresses confidence > 3 as duplicate views, even for valid rotations.
            match_count = len(match.getMatches())
            if match.confidence != 0:
                continue
            if match.num_inliers < 6:
                continue
            if match_count == 0:
                continue
            if match.H is None:
                continue
            if not np.isfinite(match.H).all():
                continue

            score = match.num_inliers / (8 + 0.3 * match_count)
            if score > 3:
                match.confidence = score
        return matches
    finally:
        matcher.collectGarbage()


# Reject non-finite or implausible camera parameters before numerical refinement or warping.
def validate_cameras(cameras, sizes):
    for camera, size in zip(cameras, sizes):
        if not np.isfinite(camera.K()).all():
            raise ValueError("Camera lens estimates contain invalid numbers.")
        if not np.isfinite(camera.R).all():
            raise ValueError("Camera rotation estimates contain invalid numbers.")
        if not camera.focal > 1:
            raise ValueError("Estimated camera focal length is too small.")
        if not camera.focal < 100 * max(size):
            raise ValueError("Estimated camera focal length is too large.")
        if camera.aspect <= 0:
            raise ValueError("Estimated camera aspect ratio must be positive.")
        camera.R = camera.R.astype(np.float32)


# Select a connected group and refine its camera directions and focal lengths together.
def align_cameras(paths, ratio):
    features, sizes, scales = find_features(paths)
    valid = []
    for index, feature in enumerate(features):
        if len(feature.keypoints) >= 8:
            valid.append(index)
    if len(valid) < 2:
        raise ValueError("Not enough detailed pictures for SIFT alignment.")
    selected = [features[index] for index in valid]
    for index, feature in enumerate(selected):
        feature.img_idx = index
    matches = match_features(selected, ratio)
    connected = [int(index) for index in cv2.detail.leaveBiggestComponent(
        selected, matches, CONNECTION_CONFIDENCE)]
    indices = [valid[index] for index in connected]
    if len(indices) < 2:
        raise ValueError("Not enough connected matches for a spherical panorama.")

    # Rebuild the reduced match graph explicitly; Python bindings differ in vector mutation.
    selected = [features[index] for index in indices]
    for index, feature in enumerate(selected):
        feature.img_idx = index
    matches = match_features(selected, ratio)
    success, cameras = cv2.detail_HomographyBasedEstimator().apply(selected, matches, None)
    if not success:
        raise ValueError("Camera direction estimation failed.")
    work_sizes = [selected[index].img_size for index in range(len(selected))]
    validate_cameras(cameras, work_sizes)
    adjuster = cv2.detail_BundleAdjusterRay()
    adjuster.setConfThresh(CONNECTION_CONFIDENCE)
    adjuster.setTermCriteria((cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6))
    success, cameras = adjuster.apply(selected, matches, cameras)
    if not success:
        raise ValueError("Camera alignment could not be refined for these pictures.")
    validate_cameras(cameras, work_sizes)
    rotations = cv2.detail.waveCorrect([camera.R for camera in cameras], cv2.detail.WAVE_CORRECT_HORIZ)
    for camera, rotation in zip(cameras, rotations):
        camera.R = rotation
    return cameras, indices, [sizes[i] for i in indices], [scales[i] for i in indices]


# Scale a camera's intrinsic matrix from its feature image to the current output resolution.
def camera_matrix(camera, work_scale, image_scale):
    matrix = camera.K().astype(np.float32)
    matrix[:2, :] *= image_scale / work_scale
    return matrix


# Calculate the spherical output rectangle before allocating image buffers.
def warp_bounds(cameras, sizes, work_scales, image_scale, sphere_scale):
    warper = cv2.PyRotationWarper("spherical", sphere_scale * image_scale)
    rectangles = []
    for camera, size, work_scale in zip(cameras, sizes, work_scales):
        scaled_size = tuple(max(1, round(value * image_scale)) for value in size)
        matrix = camera_matrix(camera, work_scale, image_scale)
        rectangles.append(warper.warpRoi(scaled_size, matrix, camera.R))
    left = min(rect[0] for rect in rectangles)
    top = min(rect[1] for rect in rectangles)
    right = max(rect[0] + rect[2] for rect in rectangles)
    bottom = max(rect[1] + rect[3] for rect in rectangles)
    return warper, (left, top, right - left, bottom - top)


# Warp a picture and a separate coverage mask, preserving genuine black image pixels.
def warp_image(path, camera, work_scale, image_scale, warper):
    image = read_image(path)
    if image_scale != 1:
        image = cv2.resize(image, None, fx=image_scale, fy=image_scale, interpolation=cv2.INTER_AREA)
    matrix = camera_matrix(camera, work_scale, image_scale)
    corner, warped = warper.warp(image, matrix, camera.R, cv2.INTER_LINEAR, cv2.BORDER_REFLECT)
    mask = np.full(image.shape[:2], 255, np.uint8)
    _, coverage = warper.warp(mask, matrix, camera.R, cv2.INTER_NEAREST, cv2.BORDER_CONSTANT)
    return corner, warped, coverage


# Find seams and brightness corrections on small spherical copies of the pictures.
def prepare_seams(paths, cameras, sizes, work_scales, sphere_scale):
    seam_scale = min(1.0, np.sqrt(SEAM_PIXELS / max(w * h for w, h in sizes)))
    for _ in range(8):
        warper, bounds = warp_bounds(cameras, sizes, work_scales, seam_scale, sphere_scale)
        reduction = min(1.0, np.sqrt(1_000_000 / (bounds[2] * bounds[3])),
                        4000 / max(bounds[2:]))
        if reduction >= 1:
            break
        seam_scale *= reduction * 0.98
    else:
        raise ValueError("Seam estimation exceeds the memory limit.")
    corners, images, masks = [], [], []
    for path, camera, work_scale in zip(paths, cameras, work_scales):
        corner, image, mask = warp_image(path, camera, work_scale, seam_scale, warper)
        corners.append(corner)
        images.append(image)
        masks.append(mask)
    compensator = cv2.detail.ExposureCompensator_createDefault(cv2.detail.ExposureCompensator_GAIN)
    compensator.feed(corners, images, masks)
    seam_finder = cv2.detail_GraphCutSeamFinder("COST_COLOR")
    masks = seam_finder.find([image.astype(np.float32) for image in images], corners, masks)
    seam_masks = []
    for mask in masks:
        if isinstance(mask, cv2.UMat):
            mask = mask.get()
        seam_masks.append(mask)
    return compensator, seam_masks


# Convert actual spherical pixel bounds into Pannellum's angular coverage settings.
def viewer_geometry(bounds, scale):
    _, top, width, height = bounds
    horizontal = degrees(width / scale)
    vertical = degrees(height / scale)
    offset = 90 - degrees((top + height / 2) / scale)
    tolerance = degrees(2 / scale)
    for angle in (horizontal, vertical, offset):
        if not isfinite(angle):
            raise ValueError("Spherical image angles must be finite.")

    if horizontal <= 0:
        raise ValueError("Spherical image width must be positive.")
    if horizontal > 360 + tolerance:
        raise ValueError("Spherical image width exceeds a full circle.")
    if vertical <= 0:
        raise ValueError("Spherical image height must be positive.")
    if vertical > 180 + tolerance:
        raise ValueError("Spherical image height exceeds the sphere.")
    if abs(offset) + vertical / 2 > 90 + tolerance:
        raise ValueError("Spherical image extends beyond a pole.")
    vertical = min(180.0, vertical)
    offset = max(-90 + vertical / 2, min(90 - vertical / 2, offset))
    return {"haov": min(360.0, horizontal), "vaov": vertical, "vOffset": offset}


# Blend spherical images at source resolution, reducing size only for the memory limit.
def compose_panorama(paths, cameras, sizes, work_scales):
    sphere_scale = float(median(camera.focal / scale for camera, scale in zip(cameras, work_scales)))
    image_scale = 1.0
    for _ in range(8):
        warper, bounds = warp_bounds(cameras, sizes, work_scales, image_scale, sphere_scale)
        width, height = bounds[2:]
        if width <= 0:
            raise ValueError("Spherical image width is empty.")
        if height <= 0:
            raise ValueError("Spherical image height is empty.")
        reduction = min(1.0, np.sqrt(MAX_OUTPUT_PIXELS / (width * height)), 16000 / max(width, height))
        if reduction >= 1:
            break
        image_scale *= reduction * 0.98
    else:
        raise ValueError("Spherical panorama exceeds the memory limit.")
    geometry = viewer_geometry(bounds, sphere_scale * image_scale)
    compensator, seams = prepare_seams(paths, cameras, sizes, work_scales, sphere_scale)
    blender = cv2.detail_MultiBandBlender()
    blender.setNumBands(5)
    blender.prepare(bounds)
    for index, (path, camera, work_scale) in enumerate(zip(paths, cameras, work_scales)):
        corner, image, mask = warp_image(path, camera, work_scale, image_scale, warper)
        compensator.apply(index, corner, image, mask)
        seam = cv2.resize(cv2.dilate(seams[index], None), (mask.shape[1], mask.shape[0]))
        blender.feed(image.astype(np.int16), cv2.bitwise_and(mask, seam), corner)
    panorama, coverage = blender.blend(None, None)
    panorama = np.clip(panorama, 0, 255).astype(np.uint8)
    panorama[coverage == 0] = 255
    if panorama.shape[:2] != (bounds[3], bounds[2]):
        raise ValueError("Spherical output does not match its viewing geometry.")
    return panorama, geometry, image_scale


# Align, project, and blend a connected subset; return its original image indices.
def stitch_spherical(paths, ratio):
    try:
        cameras, indices, sizes, scales = align_cameras(paths, ratio)
        selected_paths = [paths[index] for index in indices]
        panorama, geometry, image_scale = compose_panorama(selected_paths, cameras, sizes, scales)
        return panorama, geometry, indices, image_scale
    except cv2.error as error:
        raise ValueError(f"Spherical stitching failed: {error}") from error


QUICK_LOOKUP = """
QUICK LOOKUP

ALIGNMENT
    find_features        -> SIFT features on copies up to 0.6 megapixels.
    match_features       -> Pairwise matching with the configured Lowe ratio and RANSAC.
    align_cameras        -> Connected image group, focal estimates, joint rotation refinement.
    CONNECTION_CONFIDENCE -> Match graph cutoff, separate from the descriptor ratio setting.

SPHERICAL OUTPUT
    camera_matrix        -> Scales focal lengths and image centers consistently.
    warp_bounds          -> Predicts the image rectangle before allocation.
    prepare_seams        -> Low-resolution seam selection and brightness correction.
    compose_panorama     -> Spherical warp, multiband blending, white unfilled regions.
    viewer_geometry      -> Actual horizontal/vertical coverage and vertical center in degrees.
    MAX_OUTPUT_PIXELS    -> 16-megapixel composition limit; larger outputs are scaled down.
    stitch_spherical     -> Returns pixels, geometry, included indices, and output scale.

LIMITS
    Full 360             -> Requires connected overlap around the complete circle.
    Partial coverage     -> Retains its measured angles; never stretched to 360 degrees.
    Refinement failure   -> Reports an error rather than inventing camera directions.
"""
