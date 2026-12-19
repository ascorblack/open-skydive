import QtQuick
import QtQuick.Window

Window {
    id: root

    property string text: ""
    property bool shown: false
    property bool speaking: false

    readonly property int textWidth: 560
    readonly property int padding: 24

    visible: card.opacity > 0
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        | Qt.WindowTransparentForInput
    color: "transparent"
    width: textWidth + 2 * padding + 40
    height: 360

    Rectangle {
        id: card
        objectName: "answer"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: root.shown ? 16 : 0
        width: label.width + 2 * root.padding
        height: Math.min(label.height, 300) + 2 * 18
        radius: 22
        color: "#f21e1e20"
        border.color: "#26ffffff"
        border.width: 1
        opacity: root.shown && root.text.length > 0 ? 1 : 0
        clip: true

        Behavior on opacity { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
        Behavior on anchors.bottomMargin { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
        Behavior on height { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

        Text {
            id: label
            objectName: "answerText"
            x: root.padding
            y: 18
            width: Math.min(implicitWidth, root.textWidth)
            text: root.text
            textFormat: Text.PlainText
            color: "#ffffff"
            font.pixelSize: 19
            lineHeight: 1.25
            wrapMode: Text.Wrap
            maximumLineCount: 12
            elide: Text.ElideRight
        }

        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.leftMargin: root.padding
            anchors.rightMargin: root.padding
            height: 2
            radius: 1
            color: "#ff7a3d"
            opacity: root.speaking ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 200 } }
        }
    }
}
