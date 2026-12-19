import QtQuick
import QtQuick.Window

// The agent's own cursor. Its tip is the center of the window.
Window {
    id: root
    property bool shown: false
    property bool glides: false

    visible: pointer.opacity > 0
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        | Qt.WindowTransparentForInput
    color: "transparent"
    width: 72
    height: 72

    Behavior on x { enabled: root.glides; NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
    Behavior on y { enabled: root.glides; NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }

    Rectangle {
        id: ring
        anchors.centerIn: parent
        width: 14
        height: 14
        radius: width / 2
        color: "transparent"
        border.color: "#ff7a3d"
        border.width: 3
        opacity: 0
    }

    Canvas {
        id: pointer
        anchors.fill: parent
        opacity: root.shown ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 180 } }
        onPaint: {
            var c = getContext("2d")
            c.reset()
            c.translate(width / 2, height / 2)
            c.beginPath()
            c.moveTo(0, 0); c.lineTo(0, 21); c.lineTo(5.5, 16); c.lineTo(9.5, 24.5)
            c.lineTo(13.5, 22.6); c.lineTo(9.6, 14.6); c.lineTo(16.5, 14.6)
            c.closePath()
            c.lineJoin = "round"
            c.fillStyle = "#ff7a3d"
            c.strokeStyle = "#ffffff"
            c.lineWidth = 2
            c.fill()
            c.stroke()
        }
    }

    ParallelAnimation {
        id: pulse
        NumberAnimation { target: ring; properties: "width,height"; from: 14; to: 60; duration: 420; easing.type: Easing.OutCubic }
        NumberAnimation { target: ring; property: "opacity"; from: 1; to: 0; duration: 420 }
    }

    Timer {
        id: fade
        interval: 2500
        onTriggered: root.shown = false
    }

    function moveTo(px, py) {
        glides = shown
        x = px - width / 2
        y = py - height / 2
        shown = true
        fade.restart()
    }

    function press(px, py) {
        moveTo(px, py)
        pulse.restart()
    }
}
