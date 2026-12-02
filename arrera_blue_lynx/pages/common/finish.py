import os
import subprocess
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from arrera_blue_lynx.core.paths import get_asset_path


class FinishPage(Gtk.Overlay):
    """Écran final commun (fond d'écran plage + bouton pilule blanc Commencer →)."""

    def __init__(
        self,
        on_finish: Callable[[], None],
        wallpaper_filename: str = "wallpaper.jpg",
        title_text: str = "Arrera Blue est prêt",
        *,
        demo_mode: bool = False,
    ) -> None:
        super().__init__()
        self._on_finish = on_finish
        self._demo_mode = demo_mode

        self.set_hexpand(True)
        self.set_vexpand(True)

        # 1. Fond d'écran plein écran
        wallpaper = Gtk.Picture.new_for_filename(str(get_asset_path(wallpaper_filename)))
        wallpaper.set_content_fit(Gtk.ContentFit.COVER)
        wallpaper.set_can_shrink(True)
        wallpaper.set_hexpand(True)
        wallpaper.set_vexpand(True)
        self.set_child(wallpaper)

        # 2. Contenu par-dessus le fond d'écran
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.set_hexpand(True)
        content.set_vexpand(True)
        content.set_margin_top(48)
        content.set_margin_bottom(56)
        content.set_margin_start(32)
        content.set_margin_end(32)

        # Titre centré au milieu de l'écran
        title = Gtk.Label(label=title_text)
        title.add_css_class("welcome-title")
        title.set_halign(Gtk.Align.CENTER)
        title.set_valign(Gtk.Align.CENTER)
        title.set_vexpand(True)
        content.append(title)

        # Bouton pilule blanc "Commencer →" en bas
        self._start_btn = Gtk.Button()
        self._start_btn.add_css_class("finish-start-btn")
        self._start_btn.set_halign(Gtk.Align.CENTER)
        self._start_btn.set_valign(Gtk.Align.END)
        self._start_btn.connect("clicked", self._handle_start_clicked)

        btn_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_content.set_halign(Gtk.Align.CENTER)
        btn_content.set_valign(Gtk.Align.CENTER)

        btn_label = Gtk.Label(label="Commencer")
        btn_label.add_css_class("finish-start-label")
        btn_content.append(btn_label)

        arrow = Gtk.Image.new_from_icon_name("go-next-symbolic")
        arrow.set_pixel_size(24)
        btn_content.append(arrow)

        self._start_btn.set_child(btn_content)
        content.append(self._start_btn)

        self.add_overlay(content)

    def _handle_start_clicked(self, _btn: Gtk.Button) -> None:
        self._start_btn.set_sensitive(False)
        # Si l'OOBE est piloté par arrera-oobe.sh, le script active graphical.target + gdm
        # puis déclenche le redémarrage proprement après la fermeture de la fenêtre.
        # Un reboot lancé ici entrerait en course avec l'activation de GDM.
        managed_by_oobe_service = (
            os.environ.get("ARRERA_OOBE_MANAGED") == "1"
            or os.path.exists("/etc/arrera-oobe-edition")
        )
        if not self._demo_mode and not managed_by_oobe_service and os.geteuid() == 0:
            try:
                subprocess.Popen(
                    ["bash", "-c", "sleep 2 && (systemctl reboot || reboot)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                print(f"[FinishPage] Impossible de planifier le redémarrage : {exc}")
        self._on_finish()
