import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui as Ui

Ui.BarWidget {
  id: root
  moduleName: "io.github.shiishiji.vpn-buddy"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property string helper: decodeURIComponent(String(Qt.resolvedUrl("buddy.py")).replace(/^file:\/\//, ""))
  property var profiles: []
  property bool popupOpen: false
  property string listError: ""
  property string actionError: ""
  property string messageKey: ""
  property string actionName: ""
  property string actionUuid: ""
  property string editingUuid: ""
  property string provider: "networkmanager"
  property bool managing: false
  property var removalTarget: null
  property string diagnosticPage: ""
  property var diagnosticProfile: null
  property var details: null
  property var network: null
  readonly property bool showingProfiles: diagnosticPage === "" && editingUuid === "" && removalTarget === null
  readonly property bool connected: profiles.some(profile => profile.state === "activated")
  readonly property bool connecting: actionName === "up" || profiles.some(profile => profile.state === "activating")
  readonly property bool disconnecting: actionName === "down" || profiles.some(profile => profile.state === "deactivating")
  readonly property bool busy: actionName !== ""

  function close() { popupOpen = false }

  function refresh() {
    if (!listing.running) listing.running = true
    else refreshLater.restart()
  }

  function runAction(args) {
    if (busy) return
    actionError = ""
    messageKey = ""
    actionName = args[0]
    actionUuid = actionName === "up" || actionName === "down" ? args[1] : ""
    action.command = ["python3", "-B", helper].concat(args)
    action.running = true
  }

  function edit(profile) {
    actionError = ""
    messageKey = ""
    editingUuid = profile.uuid
    provider = profile.provider === "invalid" ? "networkmanager" : profile.provider
    reference.text = profile.reference
  }

  function showDetails(profile) {
    diagnosticProfile = profile
    details = null
    diagnosticPage = "details"
    runAction(["details", profile.uuid])
  }

  function testNetwork() {
    network = null
    diagnosticPage = "network"
    runAction(["test-network"])
  }

  function routeText(route) {
    if (!route.device) return strings.t("noRoute")
    return route.gateway ? strings.t("routeVia").arg(route.device).arg(route.gateway) : route.device
  }

  function result(text) {
    try { return JSON.parse(text) }
    catch (error) { return { ok: false, error: "helper" } }
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Ui.BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    iconComponent: Component {
      VpnIcon {
        ink: button.foreground
        locked: root.connected
        working: root.connecting || root.disconnecting
      }
    }
    tooltipText: {
      if (root.connecting) return strings.t("working.up")
      if (root.disconnecting) return strings.t("working.down")
      return strings.t(root.connected ? "barConnected" : "title")
    }
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.LeftButton) root.popupOpen = !root.popupOpen
    }
  }

  Component.onCompleted: refresh()
  onDiagnosticPageChanged: diagnosticsScroll.contentY = 0
  onPopupOpenChanged: {
    if (popupOpen) {
      refresh()
      if (!monitor.running) monitor.running = true
    } else {
      removalTarget = null
    }
  }

  Process {
    id: monitor
    command: ["stdbuf", "-oL", "nmcli", "monitor"]
    Component.onCompleted: running = true
    stdout: SplitParser { onRead: refreshLater.restart() }
  }

  Timer {
    id: refreshLater
    interval: 180
    onTriggered: root.refresh()
  }

  Process {
    id: listing
    command: ["python3", "-B", root.helper, "list"]
    stdout: StdioCollector { id: listResult }
    onExited: function() {
      const reply = root.result(listResult.text)
      const selectedUuid = root.diagnosticProfile ? root.diagnosticProfile.uuid : ""
      const previous = root.profiles.find(profile => profile.uuid === selectedUuid)
      root.listError = reply.ok ? "" : reply.error
      root.profiles = reply.ok ? reply.profiles : []
      const current = root.profiles.find(profile => profile.uuid === selectedUuid)
      if (reply.ok && root.popupOpen && root.diagnosticPage === "details" && !root.busy &&
          (current && current.state) !== (previous && previous.state)) {
        root.showDetails(root.diagnosticProfile)
      }
    }
  }

  Process {
    id: action
    stdout: StdioCollector { id: actionResult }
    onExited: function() {
      const reply = root.result(actionResult.text)
      if (!reply.ok) {
        root.actionError = reply.error
      } else if (root.actionName === "configure") {
        root.editingUuid = ""
        root.messageKey = "saved"
      } else if (root.actionName === "pair" || root.actionName === "import") {
        root.messageKey = root.actionName === "pair" ? "paired" : "imported"
      } else if (root.actionName === "delete") {
        root.removalTarget = null
        root.actionError = reply.warning || ""
        root.messageKey = "deleted"
      } else if (root.actionName === "details") {
        root.details = reply.details
      } else if (root.actionName === "test-network") {
        root.network = reply.network
      }
      root.actionName = ""
      root.actionUuid = ""
      root.refresh()
    }
  }

  FileDialog {
    id: filePicker
    title: strings.t("import")
    nameFilters: ["OpenVPN (*.ovpn *.OVPN)"]
    onAccepted: {
      root.runAction(["import", String(selectedFile)])
      root.popupOpen = true
    }
  }

  component Label: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Commons.Style.font.family
    font.pixelSize: Commons.Style.font.body
  }

  component ActionButton: Ui.Button {
    foreground: Commons.Color.popups.text
    focusable: true
  }

  component DiagnosticField: ColumnLayout {
    id: field
    property string title
    property string value
    Layout.fillWidth: true
    visible: value !== ""
    spacing: 0

    Label {
      Layout.fillWidth: true
      text: field.title
      font.bold: true
    }
    Label {
      Layout.fillWidth: true
      text: field.value
      wrapMode: Text.Wrap
    }
  }

  Ui.PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Commons.Style.space(480))
    contentHeight: popup.fittedContentHeight(content.implicitHeight, Commons.Style.space(520))

    Flickable {
      id: diagnosticsScroll
      anchors.fill: parent
      clip: true
      contentWidth: width
      contentHeight: content.implicitHeight
      boundsBehavior: Flickable.StopAtBounds

      ColumnLayout {
        id: content
        width: popup.contentWidth - popup.padding * 2 - Commons.Border.left(popup.borderSpec)
               - Commons.Border.right(popup.borderSpec)
        spacing: Commons.Style.spacing.rowGap

        RowLayout {
          Layout.fillWidth: true
          Label {
            Layout.fillWidth: true
            text: strings.t(root.diagnosticPage === "network" ? "networkTest" :
                            root.diagnosticPage === "details" ? "details" : "title")
            font.pixelSize: Commons.Style.font.heading
            font.bold: true
          }
          ActionButton {
            visible: root.diagnosticPage !== ""
            text: strings.t("back")
            enabled: !root.busy
            onClicked: {
              root.diagnosticPage = ""
              root.actionError = ""
            }
          }
          ActionButton {
            visible: root.showingProfiles && !root.managing
            text: strings.t("networkTest")
            enabled: !root.busy
            onClicked: root.testNetwork()
          }
          ActionButton {
            visible: root.showingProfiles && (root.managing || root.profiles.length > 0)
            text: strings.t(root.managing ? "done" : "manage")
            enabled: !root.busy
            onClicked: {
              root.managing = !root.managing
              root.actionError = ""
              root.messageKey = ""
            }
          }
          ActionButton {
            visible: root.showingProfiles && !root.managing
            text: strings.t("import")
            enabled: !root.busy
            onClicked: filePicker.open()
          }
        }

        Label {
          Layout.fillWidth: true
          visible: text !== ""
          wrapMode: Text.Wrap
          color: root.actionError || root.listError ? Commons.Color.urgent : Commons.Color.popups.text
          text: {
            const error = root.actionError || root.listError
            if (error) {
              const key = "error." + error
              const message = strings.t(key)
              return message === key ? strings.t("error.helper") : message
            }
            if (root.busy) return strings.t("working." + root.actionName)
            if (root.messageKey) return strings.t(root.messageKey)
            if (root.showingProfiles && root.profiles.length === 0)
              return strings.t(listing.running ? "loading" : "empty")
            return ""
          }
        }

        Repeater {
          model: root.showingProfiles ? root.profiles : []
          delegate: RowLayout {
            id: row
            required property var modelData
            required property int index
            readonly property bool isActive: modelData.state === "activated"
            readonly property bool isConnecting: modelData.state === "activating" ||
                                                 (root.actionUuid === modelData.uuid && root.actionName === "up")
            readonly property bool isDisconnecting: modelData.state === "deactivating" ||
                                                    (root.actionUuid === modelData.uuid && root.actionName === "down")
            readonly property bool isTransitioning: isConnecting || isDisconnecting
            Layout.fillWidth: true

            Rectangle {
              implicitWidth: Commons.Style.space(8)
              implicitHeight: implicitWidth
              radius: width / 2
              color: row.isTransitioning ? "#dfa73c" : row.isActive ? "#38b779" : "#df5f66"
            }
            ColumnLayout {
              Layout.fillWidth: true
              spacing: 0
              Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                text: row.modelData.name
                font.bold: true
              }
              Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                font.pixelSize: Commons.Style.font.caption
                text: strings.t("profileInfo").arg(row.modelData.backend).arg(
                  strings.t(row.isConnecting ? "working.up" : row.isDisconnecting ? "working.down" :
                            row.isActive ? "connected" : "disconnected"))
              }
            }
            ActionButton {
              visible: !root.managing
              iconText: "󰋽"
              tooltipText: strings.t("details")
              enabled: !root.busy
              onClicked: root.showDetails(row.modelData)
            }
            ActionButton {
              visible: !root.managing && row.modelData.openvpn
              enabled: !root.busy
              text: strings.t("credentials")
              onClicked: root.edit(row.modelData)
            }
            ActionButton {
              visible: !root.managing
              text: strings.t(row.isActive ? "disconnect" : "connect")
              iconText: row.isTransitioning ? "󰝲" : ""
              iconSpinning: row.isTransitioning
              enabled: !root.busy && !row.isTransitioning
              onClicked: root.runAction([row.isActive ? "down" : "up", row.modelData.uuid])
            }
            ActionButton {
              visible: root.managing
              text: "↑"
              tooltipText: strings.t("moveUp")
              enabled: !root.busy && !listing.running && row.index > 0
              onClicked: root.runAction(["move", row.modelData.uuid, "up"])
            }
            ActionButton {
              visible: root.managing
              text: "↓"
              tooltipText: strings.t("moveDown")
              enabled: !root.busy && !listing.running && row.index + 1 < root.profiles.length
              onClicked: root.runAction(["move", row.modelData.uuid, "down"])
            }
            ActionButton {
              visible: root.managing
              text: strings.t("delete")
              enabled: !root.busy && !row.isTransitioning
              onClicked: {
                root.actionError = ""
                root.messageKey = ""
                root.removalTarget = row.modelData
              }
            }
          }
        }

        ColumnLayout {
          Layout.fillWidth: true
          visible: root.diagnosticPage === "details"
          spacing: Commons.Style.spacing.rowGap

          Label {
            Layout.fillWidth: true
            font.bold: true
            wrapMode: Text.Wrap
            text: root.diagnosticProfile ? root.diagnosticProfile.name : ""
          }
          Label {
            Layout.fillWidth: true
            visible: !!root.details && !root.details.active
            text: strings.t("noTunnel")
          }
          ColumnLayout {
            id: tunnelDetails
            readonly property var snapshot: root.details && root.details.active ? root.details : null
            Layout.fillWidth: true
            visible: snapshot !== null
            DiagnosticField { title: strings.t("endpoint"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.endpoint : "" }
            DiagnosticField { title: strings.t("tunnel"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.interface : "" }
            DiagnosticField { title: strings.t("addresses"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.addresses.join(", ") : "" }
            DiagnosticField { title: strings.t("gateway"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.gateway.join(", ") : "" }
            DiagnosticField { title: strings.t("dns"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.dns.join(", ") : "" }
            DiagnosticField { title: strings.t("domains"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.domains.join(", ") : "" }
            DiagnosticField {
              title: strings.t("publicIpv4")
              value: tunnelDetails.snapshot ? root.routeText(tunnelDetails.snapshot.publicRoutes.ipv4) : ""
            }
            DiagnosticField {
              title: strings.t("publicIpv6")
              value: tunnelDetails.snapshot ? root.routeText(tunnelDetails.snapshot.publicRoutes.ipv6) : ""
            }
            DiagnosticField { title: strings.t("tunnelRoutes"); value: tunnelDetails.snapshot ? tunnelDetails.snapshot.routes.join("\n") : "" }
          }
          ActionButton {
            text: strings.t("refreshDetails")
            enabled: !root.busy
            onClicked: root.showDetails(root.diagnosticProfile)
          }
        }

        ColumnLayout {
          Layout.fillWidth: true
          visible: root.diagnosticPage === "network"
          spacing: Commons.Style.spacing.rowGap

          Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: strings.t("networkTestHint")
          }
          DiagnosticField {
            title: strings.t("publicIpv4")
            value: root.network ? root.routeText(root.network.routes.ipv4) : ""
          }
          DiagnosticField {
            title: strings.t("publicIpv6")
            value: root.network ? root.routeText(root.network.routes.ipv6) : ""
          }
          Repeater {
            model: root.network ? root.network.checks : []
            delegate: DiagnosticField {
              required property var modelData
              title: modelData.name
              value: modelData.result === "http"
                ? strings.t("test.http").arg(modelData.status).arg(Commons.I18n.formatNumber(modelData.ms))
                : strings.t("test." + modelData.result)
            }
          }
          ActionButton {
            text: strings.t("testAgain")
            enabled: !root.busy
            onClicked: root.testNetwork()
          }
        }

        ColumnLayout {
          Layout.fillWidth: true
          visible: root.removalTarget !== null
          spacing: Commons.Style.spacing.rowGap

          Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            font.bold: true
            text: root.removalTarget ? strings.t("deletePrompt").arg(root.removalTarget.name) : ""
          }
          Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: strings.t("deleteWarning")
          }
          RowLayout {
            Layout.fillWidth: true
            ActionButton {
              text: strings.t("cancel")
              enabled: !root.busy
              onClicked: { root.removalTarget = null; root.actionError = "" }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
              text: strings.t("delete")
              foreground: Commons.Color.urgent
              enabled: !root.busy && root.removalTarget !== null
              onClicked: root.runAction(["delete", root.removalTarget.uuid])
            }
          }
        }

        ColumnLayout {
          Layout.fillWidth: true
          visible: root.editingUuid !== ""
          spacing: Commons.Style.spacing.rowGap

          Ui.Dropdown {
            Layout.fillWidth: true
            label: strings.t("credentials")
            value: root.provider
            options: [
              { value: "networkmanager", label: "NetworkManager" },
              { value: "keepassxc", label: "KeePassXC" },
              { value: "secretservice", label: "Secret Service" },
              { value: "1password", label: "1Password" }
            ]
            enabled: !root.busy
            onChanged: function(value) {
              reference.clear()
              root.provider = value
            }
          }
          Ui.TextField {
            id: reference
            Layout.fillWidth: true
            visible: root.provider === "keepassxc" || root.provider === "1password"
            enabled: !root.busy
            maximumLength: 1024
            placeholderText: strings.t(root.provider === "keepassxc" ? "keepassUrl" : "opPassword")
          }
          Label {
            Layout.fillWidth: true
            visible: root.provider !== "networkmanager"
            wrapMode: Text.Wrap
            text: strings.t("usernameHint")
          }
          Label {
            Layout.fillWidth: true
            visible: root.provider === "secretservice"
            wrapMode: Text.Wrap
            text: strings.t("secretServiceHint").arg(root.editingUuid)
          }
          ActionButton {
            visible: root.provider === "keepassxc"
            enabled: !root.busy
            text: strings.t("pair")
            onClicked: root.runAction(["pair"])
          }
          RowLayout {
            Layout.fillWidth: true
            ActionButton {
              text: strings.t("back")
              enabled: !root.busy
              onClicked: { root.editingUuid = ""; root.actionError = ""; root.messageKey = "" }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
              text: strings.t("terminal")
              enabled: !root.busy
              onClicked: {
                Quickshell.execDetached(["omarchy", "launch", "terminal", "nmcli", "--ask",
                                         "connection", "up", "uuid", root.editingUuid])
                root.close()
              }
            }
            ActionButton {
              text: strings.t("save")
              enabled: !root.busy
              onClicked: root.runAction(["configure", root.editingUuid, root.provider,
                                         reference.text.trim()])
            }
          }
        }
      }
    }
  }
}
