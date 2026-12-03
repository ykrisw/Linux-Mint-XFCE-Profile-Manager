#!/usr/bin/env python3
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
from pathlib import Path
import re
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as Indicator
except (ImportError, ValueError):
    Indicator = None
import discovery
import preflight
import storage
from power_backend import PowerBackend
from transaction import Change, apply
import service_backend

class Window(Gtk.Window):
    def __init__(self):
        super().__init__(title="Linux Mint XFCE Profile Manager")
        self.set_default_size(640, 620)
        self.set_border_width(16)
        self.data = storage.load()
        self.lang = self.data.get("language", "pl")
        self.draft = {}
        self.selected = None
        self.baseline = None
        self.loading = False
        self.switch_baseline = {}
        self.switches = []
        self.last_units = None
        self.refresh_source = None
        self.tray = None
        self.system_theme = Gtk.Settings.get_default().get_property("gtk-theme-name")
        self.connect("delete-event", self.on_close)
        self.build()
        self.update_tray()
        self.refresh_source = GLib.timeout_add_seconds(10, self.auto_refresh)
        self.connect("destroy", self.stop_refresh)

    def stop_refresh(self, *args):
        if self.refresh_source is not None:
            GLib.source_remove(self.refresh_source)
            self.refresh_source = None

    def auto_refresh(self):
        if self.get_visible():
            self.refresh(automatic=True)
            self.update_active_label()
        return True

    def t(self, pl, en):
        return en if self.lang == "en" else pl

    def build(self):
        self.baseline = None
        old = self.get_child()
        if old:
            self.remove(old)
        self.apply_theme()
        theme = self.data.get("theme", "system")
        tabs = Gtk.Notebook()
        self.add(tabs)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        tabs.append_page(page, Gtk.Label(label=self.t("Profile", "Profiles")))
        self.active_label = Gtk.Label()
        page.pack_start(self.active_label, False, False, 0)
        self.profiles = Gtk.ComboBoxText()
        self.profiles.append("", self.t("Nowy profil", "New profile"))
        for name in sorted(self.data["profiles"]):
            self.profiles.append(name, name)
        page.pack_start(self.profiles, False, False, 0)
        self.edit_status = Gtk.Label()
        self.edit_status.set_xalign(0)
        self.name_row = Gtk.Stack()
        self.name_row.add_named(self.edit_status, "saved")
        self.name = Gtk.Entry()
        self.name.set_placeholder_text(self.t("Nazwa profilu", "Profile name"))
        self.new_name_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.new_name_box.pack_start(self.name, True, True, 0)
        self.new_edit_status = Gtk.Label()
        self.new_name_box.pack_start(self.new_edit_status, False, False, 0)
        self.name_row.add_named(self.new_name_box, "new")
        page.pack_start(self.name_row, False, False, 0)
        self.power = Gtk.ComboBoxText()
        try:
            available = discovery.power_profiles()
        except Exception:
            available = []
        for key, pl, en in (("performance","Wysoka wydajność","High performance"),("balanced","Zrównoważony","Balanced"),("power-saver","Oszczędzanie energii","Power saver")):
            if key in available:
                self.power.append(key, self.t(pl,en))
        page.pack_start(self.power, False, False, 0)
        page.pack_start(Gtk.Label(label=self.t("Opcjonalne funkcje — podgląd testowy", "Optional features — test preview")), False, False, 0)
        scroll = Gtk.ScrolledWindow()
        self.services = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.add(self.services)
        page.pack_start(scroll, True, True, 0)
        self.status = Gtk.Label()
        self.status.set_line_wrap(True)
        page.pack_start(self.status, False, False, 0)
        actions = Gtk.Box(spacing=8)
        page.pack_start(actions, False, False, 0)
        for label, callback in ((self.t("Usuń","Delete"),self.delete_profile),(self.t("Cofnij zmiany","Revert changes"),self.revert_profile),(self.t("Zapisz","Save"),self.save_profile)):
            b = Gtk.Button(label=label)
            b.connect("clicked", callback)
            if callback == self.revert_profile:
                self.revert_button = b
            actions.pack_start(b, True, True, 0)
        activate = Gtk.Button(label=self.t("Aktywuj","Activate"))
        self.activate_button = activate
        activate.set_sensitive(False)
        activate.connect("clicked", self.activate_selected)
        activate.set_tooltip_text(self.t("Test: energia i usługi drukowania","Pilot: power and printing services"))
        actions.pack_start(activate, True, True, 0)
        check = Gtk.Button(label=self.t("Sprawdź profil", "Check profile"))
        check.connect("clicked", self.check_profile)
        page.pack_start(check, False, False, 0)
        self.name.connect("changed", self.update_dirty)
        self.power.connect("changed", self.update_dirty)
        self.profiles.connect("changed", self.select_profile)
        self.profiles.set_active(0)
        prefs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        tabs.append_page(prefs, Gtk.Label(label=self.t("Ustawienia","Settings")))
        themes = Gtk.ComboBoxText()
        for k, pl, en in (("system","Systemowy","System"),("light","Jasny","Light"),("dark","Ciemny","Dark")):
            themes.append(k,self.t(pl,en))
        themes.set_active_id(theme)
        themes.connect("changed",lambda w:self.preference("theme",w.get_active_id()))
        prefs.pack_start(themes,False,False,0)
        languages = Gtk.ComboBoxText()
        languages.append("pl","Polski")
        languages.append("en","English")
        languages.set_active_id(self.lang)
        languages.connect("changed",lambda w:self.preference("language",w.get_active_id()))
        prefs.pack_start(languages,False,False,0)
        tray = Gtk.CheckButton(label=self.t("Wyświetl ikonę obok zegara","Show system tray icon"))
        tray.set_active(self.data.get("tray",False))
        tray.connect("toggled",lambda w:self.preference("tray",w.get_active()))
        prefs.pack_start(tray,False,False,0)
        about = Gtk.Label(label="Linux Mint XFCE Profile Manager\n"+self.t("Autor","Author")+": Krzysztof Wojciechowski\nMIT\n"+self.t("Wersja rozwojowa","Development preview"))
        tabs.append_page(about,Gtk.Label(label=self.t("O programie","About")))
        self.show_all()
        self.update_dirty()
        self.update_active_label()

    def preference(self,key,value):
        self.data[key] = value
        storage.save(self.data)
        if key == "theme":
            self.apply_theme()
            GLib.idle_add(self.refresh_edit_color)
        elif key == "tray":
            self.update_tray()
        elif key == "language":
            GLib.idle_add(self.rebuild_language)

    def apply_theme(self):
        settings = Gtk.Settings.get_default()
        theme = self.data.get("theme", "system")
        try:
            result = discovery.run("xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName")
            if result.returncode == 0 and result.stdout.strip():
                self.system_theme = result.stdout.strip()
        except (OSError, RuntimeError):
            pass
        target = self.system_theme
        match = re.fullmatch(r"(Mint-[LY])(?:-Dark(?:er)?)?(-[A-Za-z]+)?", target)
        if theme != "system" and match:
            base, accent = match.groups()
            candidate = base + ("-Dark" if theme == "dark" else "") + (accent or "")
            if (Path("/usr/share/themes") / candidate / "gtk-3.0").is_dir():
                target = candidate
        if theme == "system":
            settings.reset_property("gtk-theme-name")
            settings.reset_property("gtk-application-prefer-dark-theme")
        else:
            settings.set_property("gtk-theme-name", target)
            settings.set_property("gtk-application-prefer-dark-theme", theme == "dark")

    def rebuild_language(self):
        name, power, draft, selected = self.name.get_text(), self.power.get_active_id(), dict(self.draft), self.selected
        baseline = self.baseline
        switch_baseline = dict(self.switch_baseline)
        page = self.get_child().get_current_page()
        self.lang = self.data.get("language","pl")
        self.build()
        self.profiles.set_active_id(selected or "")
        self.name.set_text(name)
        self.power.set_active_id(power or "")
        self.draft = draft
        self.baseline = baseline
        self.switch_baseline = switch_baseline
        self.refresh()
        self.update_dirty()
        self.get_child().set_current_page(page)
        self.update_tray()
        return False

    def update_tray(self):
        if self.data.get("tray",False):
            if Indicator is None:
                self.status.set_text(self.t("Brak obsługi Ayatana AppIndicator.","Ayatana AppIndicator unavailable."))
                return
            if self.tray is None:
                self.tray = Indicator.Indicator.new("linux-mint-xfce-profile-manager", "preferences-system", Indicator.IndicatorCategory.APPLICATION_STATUS)
            menu = Gtk.Menu()
            heading = Gtk.MenuItem(label=self.t("Profile — test aktywacji","Profiles — activation pilot"))
            heading.set_sensitive(False)
            menu.append(heading)
            for name in sorted(self.data["profiles"]):
                item = Gtk.MenuItem(label=name)
                item.set_sensitive(self.can_activate(name))
                item.connect("activate", self.activate_tray, name)
                menu.append(item)
            menu.append(Gtk.SeparatorMenuItem())
            for label, callback in ((self.t("Otwórz program","Open application"), self.show_window), (self.t("Zakończ","Quit"), self.quit_app)):
                item = Gtk.MenuItem(label=label)
                item.connect("activate", callback)
                menu.append(item)
            menu.show_all()
            self.tray.set_menu(menu)
            self.tray.set_status(Indicator.IndicatorStatus.ACTIVE)
        elif self.tray is not None:
            self.tray.set_status(Indicator.IndicatorStatus.PASSIVE)

    def show_window(self, *args):
        self.get_child().set_current_page(0)
        self.show_all()
        self.update_dirty()
        self.deiconify()
        self.present()
        self.refresh()
        self.update_active_label()

    def on_close(self, *args):
        if not self.confirm_changes():
            return True
        if self.tray is not None and self.data.get("tray", False):
            self.hide()
            return True
        return False

    def quit_app(self, *args):
        if not self.confirm_changes():
            return
        if self.tray is not None:
            self.tray.set_status(Indicator.IndicatorStatus.PASSIVE)
        self.destroy()

    def select_profile(self,*args):
        if self.loading:
            return
        target = self.profiles.get_active_id()
        if self.baseline is not None and target != self.selected:
            if not self.confirm_changes():
                self.loading = True
                self.profiles.set_active_id(self.selected or "")
                self.loading = False
                return
            self.loading = True
            self.profiles.set_active_id(target or "")
            self.loading = False
        self.load_profile(target)

    def load_profile(self, target):
        self.loading = True
        self.selected = target
        self.switch_baseline = {}
        p = self.data["profiles"].get(self.selected,{})
        self.draft = dict(p.get("services",{}))
        self.name.set_text(self.selected or "")
        desired = p.get("power")
        if not desired:
            try:
                result = discovery.run("powerprofilesctl", "get")
                desired = result.stdout.strip() if result.returncode == 0 else None
            except Exception:
                desired = None
        if not desired or not self.power.set_active_id(desired):
            self.power.set_active(-1)
        self.baseline = self.snapshot()
        self.refresh()
        self.loading = False
        self.update_dirty()

    def snapshot(self):
        return (self.name.get_text(), self.power.get_active_id(), dict(self.draft))

    def dirty(self):
        return self.baseline is not None and self.snapshot() != self.baseline

    def refresh_edit_color(self):
        self.update_dirty()
        return False

    def accent_color(self):
        context = self.edit_status.get_style_context()
        for key in ("theme_selected_bg_color", "accent_bg_color", "selected_bg_color"):
            found, color = context.lookup_color(key)
            if found:
                return "#{:02x}{:02x}{:02x}".format(round(color.red * 255), round(color.green * 255), round(color.blue * 255))
        return None

    def update_dirty(self, *args):
        if self.loading or self.baseline is None:
            return
        name = self.name.get_text().strip() or self.t("Nowy profil","New profile")
        self.name_row.set_visible_child_name("saved" if self.selected else "new")
        accent = self.accent_color()
        def highlighted(value):
            escaped = GLib.markup_escape_text(value)
            return '<span foreground="' + accent + '">' + escaped + '</span>' if accent else escaped
        message = highlighted(self.t("Niezapisane zmiany","Unsaved changes"))
        self.new_edit_status.set_markup(message if self.dirty() else "")
        if self.dirty():
            self.edit_status.set_markup("<b>" + GLib.markup_escape_text(name) + highlighted(" *") + "</b>  " + message)
        else:
            self.edit_status.set_text(name)
        self.revert_button.set_sensitive(self.dirty())
        self.activate_button.set_sensitive(not self.dirty() and self.can_activate(self.selected))

    def revert_profile(self, *args):
        if self.baseline is None:
            return
        self.loading = True
        name, power, draft = self.baseline
        self.name.set_text(name)
        if power:
            self.power.set_active_id(power)
        else:
            self.power.set_active(-1)
        self.draft = dict(draft)
        self.switch_baseline = {}
        self.refresh()
        self.loading = False
        self.update_dirty()

    def confirm_changes(self):
        if not self.dirty():
            return True
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE, text=self.t("Zapisać zmiany w profilu?","Save profile changes?"))
        dialog.add_button(self.t("Anuluj","Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(self.t("Odrzuć zmiany","Discard changes"), Gtk.ResponseType.REJECT)
        dialog.add_button(self.t("Zapisz","Save"), Gtk.ResponseType.ACCEPT)
        answer = dialog.run()
        dialog.destroy()
        if answer == Gtk.ResponseType.ACCEPT:
            return self.save_profile()
        if answer == Gtk.ResponseType.REJECT:
            self.revert_profile()
            return True
        return False

    def switch_changed(self, widget, param, unit):
        if self.loading:
            return
        value = widget.get_active()
        original = self.baseline[2] if self.baseline else {}
        if unit not in original and value == self.switch_baseline.get(unit):
            self.draft.pop(unit, None)
        else:
            self.draft[unit] = value
        self.update_dirty()

    def refresh(self,*args,automatic=False):
        try:
            units = discovery.discover()
        except Exception as exc:
            self.last_units = None
            for child in self.services.get_children():
                self.services.remove(child)
            self.status.set_text(self.t("Błąd odczytu: ","Discovery error: ")+str(exc))
            return
        if automatic and units == self.last_units:
            return
        self.last_units = units
        for child in self.services.get_children():
            self.services.remove(child)
        for unit,state in units.items():
            row = Gtk.Box(spacing=10)
            label = Gtk.Label(label=discovery.CANDIDATES[unit][self.lang=="en"])
            label.set_xalign(0)
            row.pack_start(label,True,True,0)
            indicator = Gtk.Label()
            color = "#27843d" if state=="active" else "#c33a3a" if state=="inactive" else "#777777"
            status = self.t("Aktywna","Active") if state=="active" else self.t("Nieaktywna","Inactive") if state=="inactive" else state
            indicator.set_markup('<span foreground="'+color+'">'+GLib.markup_escape_text(status)+'</span>')
            row.pack_start(indicator,False,False,0)
            switch = Gtk.Switch()
            if unit not in self.draft:
                self.switch_baseline[unit] = state == "active"
            switch.set_active(self.draft.get(unit,state=="active"))
            switch.set_sensitive(state in ("active","inactive"))
            switch.connect("notify::active",self.switch_changed,unit)
            row.pack_start(switch,False,False,0)
            self.services.pack_start(row,False,False,0)
        self.services.show_all()
        self.status.set_text(self.t("Tryb testowy: zapis nie zmienia systemu.","Preview: saving does not change system settings."))

    def can_activate(self, name):
        p = self.data["profiles"].get(name)
        return bool(p and service_backend.supported(p) and p.get("power") in ("performance", "balanced", "power-saver"))

    def update_active_label(self):
        name = self.data.get("last_power_profile")
        profile = self.data["profiles"].get(name, {})
        try:
            current = PowerBackend().read("power")
        except Exception:
            current = None
        labels = {"performance": self.t("Wysoka wydajność","High performance"), "balanced": self.t("Zrównoważony","Balanced"), "power-saver": self.t("Oszczędzanie energii","Power saver")}
        matches = bool(name and self.can_activate(name) and profile.get("power") == current)
        if matches:
            try:
                matches = all(service_backend.ServiceBackend().read(k) == ("active" if v else "inactive") for k,v in profile["services"].items())
            except Exception:
                matches = False
        active = name if matches else self.t("brak potwierdzonego","none verified")
        self.active_label.set_text(self.t("Profil pracy: ","Work profile: ") + active + "\n" + self.t("Energia: ","Power: ") + labels.get(current, self.t("nieznany","unknown")))

    def activate_selected(self, *args):
        if not self.dirty():
            self.activate_power(self.selected)

    def activate_tray(self, widget, name):
        self.activate_power(name)

    def activate_power(self, name):
        if not self.can_activate(name):
            return
        profile = self.data["profiles"][name]
        backend = PowerBackend()
        try:
            if profile["services"]:
                dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.OK_CANCEL, text=self.t("Zmienić stan usług drukowania?","Change printing services state?"))
                dialog.format_secondary_text(self.t("Zmiana dotyczy bieżącej sesji. Może przerwać drukowanie lub wykrywanie drukarek. Przed zatwierdzeniem zakończ zadania drukowania.","Runtime change only. Printing or printer discovery may be interrupted. Finish print jobs before confirming."))
                answer = dialog.run()
                dialog.destroy()
                if answer != Gtk.ResponseType.OK:
                    return
                service_backend.activate(profile)
            else:
                apply([Change("power", profile["power"])], backend)
        except Exception as exc:
            self.show_window()
            self.status.set_text(self.t("Błąd aktywacji: ","Activation error: ") + str(exc))
            self.update_active_label()
            return
        self.data["last_power_profile"] = name
        try:
            storage.save(self.data)
        except Exception as exc:
            self.show_window()
            self.status.set_text(self.t("Energia zmieniona, błąd zapisu: ","Power changed, storage error: ") + str(exc))
        else:
            self.status.set_text(self.t("Profil zastosowany.","Profile applied."))
        self.refresh()
        self.update_active_label()

    def check_profile(self, *args):
        try:
            rows, issues = preflight.preview({"power": self.power.get_active_id(), "services": self.draft})
            lines = [unit + ": " + str(row["current"]) + " → " + (self.t("włącz", "on") if row["desired"] else self.t("wyłącz", "off")) for unit, row in rows.items()]
            lines += issues
            details = "\n".join(lines) or self.t("Brak zmian usług.", "No service changes.")
            title = self.t("Wymagana dalsza kontrola", "Further review required") if issues else self.t("Wstępna kontrola zakończona", "Preliminary check complete")
        except Exception as exc:
            title = self.t("Błąd kontroli", "Check error")
            details = str(exc)
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.INFO, buttons=Gtk.ButtonsType.OK, text=title)
        dialog.format_secondary_text(details + "\n\n" + self.t("Test tylko do odczytu. Nie zmienia systemu.", "Read-only test. No system changes."))
        dialog.run()
        dialog.destroy()

    def delete_profile(self,*args):
        if not self.selected:
            return
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.YES_NO, text=self.t("Usunąć profil?","Delete profile?"))
        dialog.format_secondary_text(self.selected)
        answer = dialog.run()
        dialog.destroy()
        if answer != Gtk.ResponseType.YES:
            return
        del self.data["profiles"][self.selected]
        if self.data.get("last_power_profile") == self.selected:
            self.data.pop("last_power_profile", None)
        storage.save(self.data)
        self.build()
        self.update_tray()

    def save_profile(self,*args):
        name = self.name.get_text().strip()
        if not self.power.get_active_id():
            self.status.set_text(self.t("Wybierz dostępny profil energetyczny.","Select an available power profile."))
            return False
        if not name or (name in self.data["profiles"] and name != self.selected):
            self.status.set_text(self.t("Podaj unikalną nazwę.","Enter a unique name."))
            return False
        if self.selected and self.selected != name:
            self.data["profiles"].pop(self.selected,None)
        if self.data.get("last_power_profile") == self.selected and self.dirty():
            self.data.pop("last_power_profile", None)
        self.data["profiles"][name] = {"power":self.power.get_active_id(),"services":dict(self.draft)}
        storage.save(self.data)
        self.build()
        self.profiles.set_active_id(name)
        self.update_tray()
        return True

if __name__ == "__main__":
    window = Window()
    window.connect("destroy", Gtk.main_quit)
    window.show_all()
    Gtk.main()
