import QtQuick
import QtQuick.Shapes
import qs.Commons as Commons

Item {
  id: root
  required property color ink
  required property bool locked
  required property bool working
  width: 24
  height: 24

  Shape {
    x: root.working ? 4.2 : 0
    y: root.working ? 4.7 : 0
    width: root.width
    height: root.height
    scale: root.working ? 0.78 : 1
    transformOrigin: Item.TopLeft
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      fillColor: root.ink
      fillRule: ShapePath.OddEvenFill
      strokeWidth: -1
      // Fox silhouette with two cut-out eyes.
      PathSvg {
        path: "M 2 2 L 7.4 5.5 H 12.6 L 18 2 L 17 10.5 L 14 13.7 L 10 16.7 L 6 13.7 L 3 10.5 Z "
            + "M 4.8 8.5 L 8.7 10.6 L 6.2 11.1 Z M 15.2 8.5 L 11.3 10.6 L 13.8 11.1 Z"
      }
    }
  }

  Shape {
    anchors.fill: parent
    visible: !root.working
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      fillColor: "transparent"
      strokeColor: root.ink
      strokeWidth: 1.7
      capStyle: ShapePath.RoundCap
      PathSvg {
        path: root.locked ? "M 15.3 15.4 V 12.8 A 2.8 2.8 0 0 1 20.9 12.8 V 15.4"
                          : "M 20.9 15.4 V 12.8 A 2.8 2.8 0 0 0 15.7 11.4"
      }
    }
    ShapePath {
      fillColor: root.locked ? root.ink : "transparent"
      strokeColor: root.ink
      strokeWidth: 1.7
      PathSvg {
        path: "M 14.3 15.6 H 21.9 Q 23 15.6 23 16.7 V 21.1 Q 23 22.2 21.9 22.2 "
            + "H 14.3 Q 13.2 22.2 13.2 21.1 V 16.7 Q 13.2 15.6 14.3 15.6 Z"
      }
    }
  }

  Shape {
    id: spinner
    anchors.fill: parent
    visible: root.working
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      fillColor: "transparent"
      strokeColor: root.ink
      strokeWidth: 1.9
      capStyle: ShapePath.RoundCap
      PathSvg { path: "M 12 1.3 A 10.7 10.7 0 1 1 2 8.2" }
    }

    RotationAnimation on rotation {
      from: 0
      to: 360
      duration: Commons.Style.duration(900)
      loops: Animation.Infinite
      running: spinner.visible && !Commons.Style.reduceMotion
    }
  }
}
