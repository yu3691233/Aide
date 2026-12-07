package cc.aidelink.app.ui.screens.chat.components

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import cc.aidelink.app.domain.model.bridge.MonitorInfo
import cc.aidelink.app.domain.model.bridge.InputPoint
import cc.aidelink.app.ui.screens.chat.AideLinkChatViewModel
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Switch
import androidx.compose.material3.RangeSlider
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.ui.text.font.FontWeight

private data class CalibrationGeometry(
    val drawLeft: Int = 0,
    val drawTop: Int = 0,
    val drawSrcWidth: Int = 0,
    val drawSrcHeight: Int = 0,
    val dstX: Float = 0f,
    val dstY: Float = 0f,
    val dstW: Float = 0f,
    val dstH: Float = 0f,
    val scaleFactorX: Float = 1f,
    val scaleFactorY: Float = 1f,
    val origW: Int = 0,
    val origH: Int = 0
)

private fun computeCalibrationGeometry(
    imgWidth: Int, imgHeight: Int,
    scaledCropLeft: Float, scaledCropRight: Float, scaledCropTop: Float, scaledCropBottom: Float,
    canvasW: Float, canvasH: Float,
    scaleFactorX: Float, scaleFactorY: Float,
    origW: Int, origH: Int
): CalibrationGeometry {
    val drawLeft = scaledCropLeft.toInt().coerceIn(0, imgWidth - 1)
    val drawRight = scaledCropRight.toInt().coerceIn(0, imgWidth - drawLeft - 1)
    val drawBottom = scaledCropBottom.toInt().coerceIn(0, imgHeight - 1)
    val drawSrcWidth = imgWidth - drawLeft - drawRight
    val endY = (imgHeight - drawBottom).coerceIn(1, imgHeight)
    if (drawSrcWidth <= 0 || endY <= 0 || canvasW <= 0 || canvasH <= 0) {
        return CalibrationGeometry(
            scaleFactorX = scaleFactorX, scaleFactorY = scaleFactorY,
            origW = origW, origH = origH
        )
    }
    // 始终保持画面宽度与屏幕容器宽度一致（无左右黑边）；
    // 从底边 endY 向上截取能填满容器的源图高度，不受旧 cropTop 限制：
    // 调大下边距时，底部上移，顶部同步向下展开原图上方的更多画面，直到抵达原图顶部 0。
    val dstW = canvasW
    val neededSrcH = (drawSrcWidth.toFloat() * (canvasH / canvasW)).toInt().coerceAtLeast(1)
    val visibleSrcTop: Int
    val visibleSrcHeight: Int
    val dstH: Float
    val dstY: Float
    if (endY >= neededSrcH) {
        visibleSrcHeight = neededSrcH
        visibleSrcTop = endY - neededSrcH
        dstH = canvasH
        dstY = 0f
    } else {
        visibleSrcTop = 0
        visibleSrcHeight = endY
        dstH = canvasW * (visibleSrcHeight.toFloat() / drawSrcWidth.toFloat())
        dstY = ((canvasH - dstH) / 2f).coerceAtLeast(0f)
    }
    return CalibrationGeometry(
        drawLeft = drawLeft, drawTop = visibleSrcTop,
        drawSrcWidth = drawSrcWidth, drawSrcHeight = visibleSrcHeight,
        dstX = 0f, dstY = dstY, dstW = dstW, dstH = dstH,
        scaleFactorX = scaleFactorX, scaleFactorY = scaleFactorY,
        origW = origW, origH = origH
    )
}

@Composable
fun ZoomableLiveMonitorDialog(
    ideName: String = "IDE",
    image: ImageBitmap,
    isEditing: Boolean,
    cropSource: AideLinkChatViewModel.DialogCropSource?,
    onSelectCropSource: (AideLinkChatViewModel.DialogCropSource?) -> Unit,
    intervalMs: Long,
    cropLeft: Int,
    cropRight: Int,
    cropTop: Int,
    cropBottom: Int,
    originalWidth: Int,
    originalHeight: Int,
    dialogPosition: String = "center",
    focusInputEnabled: Boolean = false,
    inputPoint: InputPoint? = null,
    onInputPointChange: (Float, Float) -> Unit = { _, _ -> },
    onFocusInputEnabledChange: (Boolean) -> Unit = {},
    onBindWindow: () -> Unit = {},
    onDialogPositionChange: (String) -> Unit = {},
    onAdjustInterval: (Long) -> Unit,
    onSetInterval: (Long) -> Unit,
    onCropChange: (String, Int) -> Unit,
    onCropSave: () -> Unit,
    onCropCapture: (left: Int, right: Int, top: Int, bottom: Int) -> Unit,
    onDismiss: () -> Unit,
    monitors: List<MonitorInfo> = emptyList(),
    selectedMonitor: String? = null,
    windowFound: Boolean = true,
    onSwitchMonitor: (String) -> Unit = {},
    autoCalibrating: Boolean = false,
    autoCalibrateHint: String? = null,
    onAutoCalibrateWidthAndInput: () -> Unit = {},
) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var inputCalibration by remember { mutableStateOf(false) }
    val scaleFactorX = if (originalWidth > 0) image.width.toFloat() / originalWidth.toFloat() else 1f
    val scaleFactorY = if (originalHeight > 0) image.height.toFloat() / originalHeight.toFloat() else 1f

    val imgW = image.width.toFloat()
    val imgH = image.height.toFloat()
    val scaledCropLeft = (cropLeft * scaleFactorX).coerceIn(0f, imgW - 1f)
    val scaledCropRight = (cropRight * scaleFactorX).coerceIn(0f, imgW - scaledCropLeft - 1f)
    val scaledCropTop = (cropTop * scaleFactorY).coerceIn(0f, imgH - 1f)
    val scaledCropBottom = (cropBottom * scaleFactorY).coerceIn(0f, imgH - scaledCropTop - 1f)

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(modifier = Modifier.fillMaxSize(), color = Color.Black) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .navigationBarsPadding()
            ) {
                // Top Controls: 关闭按钮 + 时间调整
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(38.dp)
                        .padding(horizontal = 12.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    IconButton(
                        onClick = onDismiss,
                        modifier = Modifier
                            .size(34.dp)
                            .background(Color.Black.copy(alpha = 0.5f), CircleShape)
                    ) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = Color.White, modifier = Modifier.size(18.dp))
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.background(Color.Black.copy(alpha = 0.6f), RoundedCornerShape(20.dp))
                    ) {
                        Text(ideName, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 10.dp))
                        IconButton(
                            onClick = { onAdjustInterval(-monitorAdjustStep(intervalMs)) },
                            modifier = Modifier.size(32.dp)
                        ) {
                            Icon(Icons.Default.Remove, contentDescription = "减小间隔", tint = Color.White, modifier = Modifier.size(18.dp))
                        }
                        Text(
                            text = formatMonitorInterval(intervalMs),
                            color = Color.White,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 4.dp)
                        )
                        IconButton(
                            onClick = { onAdjustInterval(monitorAdjustStep(intervalMs)) },
                            modifier = Modifier.size(32.dp)
                        ) {
                            Icon(Icons.Default.Add, contentDescription = "增大间隔", tint = Color.White, modifier = Modifier.size(18.dp))
                        }
                    }
                }


                // Middle: Zoomable Canvas Box (occupying remaining space)
                var boxSize by remember { mutableStateOf(IntSize(0, 0)) }
                val geometryState = remember { mutableStateOf(CalibrationGeometry()) }
                LaunchedEffect(boxSize, image.width, image.height, originalWidth, originalHeight,
                    scaledCropLeft, scaledCropRight, scaledCropTop, scaledCropBottom) {
                    geometryState.value = computeCalibrationGeometry(
                        image.width, image.height,
                        scaledCropLeft, scaledCropRight, scaledCropTop, scaledCropBottom,
                        boxSize.width.toFloat(), boxSize.height.toFloat(),
                        scaleFactorX, scaleFactorY,
                        originalWidth, originalHeight
                    )
                }
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .onSizeChanged { boxSize = it }
                        .pointerInput(Unit) {
                            detectTransformGestures { _, pan, zoom, _ ->
                                val newScale = (scale * zoom).coerceIn(1f, 5f)
                                scale = newScale
                                offset = if (newScale <= 1f) Offset.Zero else offset + pan
                            }
                        }
                        .graphicsLayer(
                            scaleX = scale,
                            scaleY = scale,
                            translationX = offset.x,
                            translationY = offset.y,
                            transformOrigin = TransformOrigin.Center
                        ),
                    contentAlignment = Alignment.Center
                ) {
                    val g = geometryState.value
                    Canvas(modifier = Modifier.fillMaxSize()) {
                        if (g.drawSrcWidth > 0 && g.drawSrcHeight > 0) {
                            drawImage(
                                image = image,
                                srcOffset = IntOffset(g.drawLeft, g.drawTop),
                                srcSize = IntSize(g.drawSrcWidth, g.drawSrcHeight),
                                dstOffset = IntOffset(g.dstX.toInt(), g.dstY.toInt()),
                                dstSize = IntSize(g.dstW.toInt(), g.dstH.toInt())
                            )
                        }
                    }
                    if (inputCalibration) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .pointerInput(Unit) {
                                    detectTapGestures { point ->
                                        val geo = geometryState.value
                                        if (geo.drawSrcWidth > 0 && geo.drawSrcHeight > 0 && geo.dstW > 0 && geo.dstH > 0) {
                                            val relX = (point.x - geo.dstX) / geo.dstW
                                            val relY = (point.y - geo.dstY) / geo.dstH
                                            val srcX = geo.drawLeft + (relX * geo.drawSrcWidth)
                                            val srcY = geo.drawTop + (relY * geo.drawSrcHeight)
                                            val origX = srcX / geo.scaleFactorX
                                            val origY = srcY / geo.scaleFactorY
                                            onInputPointChange(
                                                (origX / geo.origW).coerceIn(0f, 0.99f),
                                                (origY / geo.origH).coerceIn(0f, 0.99f)
                                            )
                                        }
                                        inputCalibration = false
                                    }
                                }
                        )
                    }
                    if (focusInputEnabled && inputPoint != null) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val geo = geometryState.value
                            if (geo.drawSrcWidth > 0 && geo.drawSrcHeight > 0 && geo.dstW > 0 && geo.dstH > 0) {
                                val origPx = (inputPoint.x + inputPoint.width / 2f) * geo.origW
                                val origPy = (inputPoint.y + inputPoint.height / 2f) * geo.origH
                                val dispX = origPx * geo.scaleFactorX
                                val dispY = origPy * geo.scaleFactorY
                                val cropRelX = (dispX - geo.drawLeft) / geo.drawSrcWidth
                                val cropRelY = (dispY - geo.drawTop) / geo.drawSrcHeight
                                val centerX = geo.dstX + cropRelX * geo.dstW
                                val centerY = geo.dstY + cropRelY * geo.dstH
                                drawCircle(
                                    color = Color(0xFF3FB950),
                                    radius = 8f,
                                    center = Offset(centerX, centerY)
                                )
                            }
                        }
                    }
                }

                Spacer(modifier = Modifier.height(8.dp))

                // Compact Monitors Switcher below screenshot (独立一行，避免挤压右侧选项)
                if (monitors.size > 1 || (!windowFound && monitors.isNotEmpty())) {
                    Surface(
                        color = Color.Black.copy(alpha = 0.5f),
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(start = 16.dp, end = 16.dp, bottom = 8.dp)
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp)
                        ) {
                            Text(
                                text = if (windowFound) "屏幕:" else "⚠️ 屏幕:",
                                color = if (windowFound) Color.White else Color.Yellow,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold
                            )
                            Row(
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                                modifier = Modifier
                                    .weight(1f)
                                    .horizontalScroll(rememberScrollState()),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                monitors.forEach { mon ->
                                    val isSelected = selectedMonitor == mon.name || (selectedMonitor == null && mon.primary)
                                    FilterChip(
                                        selected = isSelected,
                                        onClick = { onSwitchMonitor(mon.name) },
                                        label = {
                                            Text(
                                                text = if (mon.primary) "主屏" else "${mon.width}x${mon.height}",
                                                fontSize = 10.sp,
                                                maxLines = 1
                                            )
                                        },
                                        colors = FilterChipDefaults.filterChipColors(
                                            selectedContainerColor = Color.Yellow,
                                            selectedLabelColor = Color.Black,
                                            containerColor = Color.White.copy(alpha = 0.15f),
                                            labelColor = Color.White
                                        ),
                                        modifier = Modifier.height(28.dp)
                                    )
                                }
                            }
                        }
                    }
                }

                if (!windowFound) Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text("绑定窗口", color = Color.White, fontSize = 11.sp)
                    Button(onClick = onBindWindow, modifier = Modifier.height(32.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF58A6FF))) {
                        Text("绑定", fontSize = 11.sp)
                    }
                }

                // Bottom Panel: 底部控制面板（边距调整）
                Surface(
                    color = Color.Black.copy(alpha = 0.7f),
                    shape = RoundedCornerShape(20.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 16.dp, end = 16.dp, bottom = 16.dp)
                ) {
                    Column(
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        // 第 1 行：一键自动定宽 + 对话区位置（左/中/右）
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Button(
                                onClick = onAutoCalibrateWidthAndInput,
                                enabled = !autoCalibrating,
                                modifier = Modifier.height(30.dp),
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 10.dp, vertical = 0.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = Color(0xFF58A6FF),
                                    contentColor = Color.Black
                                )
                            ) {
                                Text(
                                    if (autoCalibrating) "识别中..." else "一键自动定宽",
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold
                                )
                            }
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(4.dp)
                            ) {
                                mapOf("left" to "左", "center" to "中", "right" to "右").forEach { (pos, label) ->
                                    FilterChip(
                                        selected = dialogPosition == pos,
                                        onClick = { onDialogPositionChange(pos) },
                                        label = { Text(label, fontSize = 10.sp) },
                                        colors = FilterChipDefaults.filterChipColors(
                                            selectedContainerColor = Color(0xFF58A6FF),
                                            selectedLabelColor = Color.Black,
                                            containerColor = Color.White.copy(alpha = 0.15f),
                                            labelColor = Color.White
                                        ),
                                        modifier = Modifier.height(26.dp)
                                    )
                                }
                            }
                        }

                        if (!autoCalibrateHint.isNullOrBlank()) {
                            Text(
                                text = autoCalibrateHint,
                                color = Color(0xFF79C0FF),
                                fontSize = 10.sp,
                                maxLines = 1
                            )
                        }

                        // 第 2 行：校准输入框 + 聚焦开关
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Button(
                                onClick = { inputCalibration = true },
                                modifier = Modifier.height(30.dp),
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 10.dp, vertical = 0.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (focusInputEnabled && inputPoint != null) Color(0xFF3FB950) else Color.White.copy(alpha = 0.2f),
                                    contentColor = if (focusInputEnabled && inputPoint != null) Color.Black else Color.White
                                )
                            ) {
                                Text(
                                    when {
                                        inputCalibration -> "点击截图中的输入框"
                                        focusInputEnabled && inputPoint != null -> "重设输入框(已设)"
                                        else -> "校准输入框"
                                    },
                                    fontSize = 11.sp
                                )
                            }
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text("聚焦", color = Color.White, fontSize = 11.sp)
                                Switch(checked = focusInputEnabled, onCheckedChange = onFocusInputEnabledChange)
                            }
                        }

                        val curSrcW = (imgW - scaledCropLeft - scaledCropRight).coerceAtLeast(1f)
                        val neededSrcH = if (boxSize.width > 0 && boxSize.height > 0) {
                            curSrcW * (boxSize.height.toFloat() / boxSize.width.toFloat())
                        } else {
                            10f
                        }
                        // 当原图总高度足够填满容器时，下边距最大只能调到“顶部刚好抵达原图 0”为止（绝不出现顶部黑边）；
                        // 若尚未裁窄导致原图本身比容器所需高度矮，则允许自由调节底部裁切。
                        val maxBottom = if (imgH > neededSrcH + 1f) {
                            (imgH - neededSrcH).coerceAtLeast(1f)
                        } else {
                            (imgH - 10f).coerceAtLeast(1f)
                        }

                        // 第 3 行：左右边距 RangeSlider（双击重置）
                        Column(modifier = Modifier.fillMaxWidth()) {
                            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text("左右", color = Color.White.copy(alpha = 0.85f), fontSize = 10.sp)
                                Text("$cropLeft / $cropRight", color = Color.White.copy(alpha = 0.65f), fontSize = 10.sp)
                            }
                            @OptIn(ExperimentalMaterial3Api::class)
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .pointerInput(Unit) {
                                        detectTapGestures(
                                            onDoubleTap = {
                                                onCropChange("left", 0)
                                                onCropChange("right", 0)
                                            }
                                        )
                                    }
                            ) {
                                val minSpan = minOf(10f, imgW).coerceAtLeast(1f)
                                val safeSliderStart = scaledCropLeft.coerceIn(0f, (imgW - minSpan).coerceAtLeast(0f))
                                val safeSliderEnd = (imgW - scaledCropRight).coerceIn(safeSliderStart + minSpan, imgW)
                                RangeSlider(
                                    value = safeSliderStart..safeSliderEnd,
                                    onValueChange = { range ->
                                        val newLeft = (range.start / scaleFactorX).toInt().coerceAtLeast(0)
                                        val newRight = ((imgW - range.endInclusive) / scaleFactorX).toInt().coerceAtLeast(0)
                                        onCropChange("left", newLeft)
                                        onCropChange("right", newRight)
                                    },
                                    valueRange = 0f..image.width.toFloat(),
                                    modifier = Modifier.fillMaxWidth().height(28.dp),
                                    colors = SliderDefaults.colors(thumbColor = Color.Yellow, activeTrackColor = Color.Yellow)
                                )
                            }
                        }

                        // 第 4 行：下边距滑块 + 应用裁剪按钮并排
                        val initCropBottom = remember { cropBottom }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Text("下:$cropBottom", color = Color.White.copy(alpha = 0.85f), fontSize = 10.sp)
                                    Text(
                                        "重置",
                                        color = Color(0xFF58A6FF),
                                        fontSize = 10.sp,
                                        modifier = Modifier
                                            .clickable {
                                                onCropChange("bottom", initCropBottom)
                                            }
                                            .background(Color.White.copy(alpha = 0.1f), RoundedCornerShape(4.dp))
                                            .padding(horizontal = 6.dp, vertical = 1.dp)
                                    )
                                }
                                Slider(
                                    value = scaledCropBottom.coerceIn(0f, maxBottom),
                                    onValueChange = { value ->
                                        val newBottom = (value / scaleFactorY).toInt().coerceAtLeast(0)
                                        if (cropTop != 0) onCropChange("top", 0)
                                        onCropChange("bottom", newBottom)
                                    },
                                    valueRange = 0f..maxBottom,
                                    modifier = Modifier.fillMaxWidth().height(28.dp),
                                    colors = SliderDefaults.colors(thumbColor = Color.Yellow, activeTrackColor = Color.Yellow)
                                )
                            }

                            Button(
                                onClick = { onCropSave() },
                                modifier = Modifier.height(38.dp),
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 14.dp, vertical = 0.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = Color.Yellow,
                                    contentColor = Color.Black
                                )
                            ) {
                                Icon(Icons.Default.Check, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(modifier = Modifier.width(4.dp))
                                Text("应用裁剪", fontSize = 12.sp, fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }
        }
    }
}
