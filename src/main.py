#!/usr/bin/env python3
import copy
import json
import subprocess
import re
from threading import Thread
from pathlib import Path
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk, GLib, Gio
try:
    gi.require_version('AyatanaAppIndicator3','0.1')
    from gi.repository import AyatanaAppIndicator3 as Indicator
except (ImportError, ValueError):
    Indicator = None
import discovery, profile_password, storage, service_backend
from input_safety import INPUT_CHECK_PREFIX, InputSafetyError
from power_backend import PowerBackend
from usb_policy import USB, UsbInputSafetyError

class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app,title='Linux Mint XFCE Profile Manager')
        self.set_default_size(640,620)
        self.set_border_width(16)
        self.data=storage.load()
        self.lang=self.data.get('language','pl')
        self.loading=False
        self.selected=None
        self.baseline=None
        self.draft={}
        self.switch_baseline={}
        self.last_units=None
        self.service_rows = {}
        self.rendered_services = {}
        self.catalog_refreshing = False
        self.catalog_refresh_pending = False
        self.closed = False
        self.tray=None
        self.system_theme=Gtk.Settings.get_default().get_property('gtk-theme-name')
        self.connect('delete-event',self.on_close)
        self.build()
        self.update_tray()
        self.timer=GLib.timeout_add_seconds(10,self.auto_refresh)
        self.connect('destroy', self.stop_refresh)

    def stop_refresh(self, *_):
        self.closed = True
        GLib.source_remove(self.timer)

    def t(self,pl,en): return en if self.lang=='en' else pl
    def commit_data(self,new):
        try:
            storage.save(new)
        except Exception as exc:
            self.message(self.t('Błąd zapisu','Save error'),str(exc),Gtk.MessageType.ERROR)
            return False
        self.data=new
        return True
    def message(self,title,detail,kind=Gtk.MessageType.INFO):
        d=Gtk.MessageDialog(transient_for=self,modal=True,message_type=kind,buttons=Gtk.ButtonsType.OK,text=title)
        d.format_secondary_text(detail); d.run(); d.destroy()
    def confirm(self,title,detail):
        d=Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.OK_CANCEL,text=title)
        d.format_secondary_text(detail); result=d.run(); d.destroy(); return result==Gtk.ResponseType.OK
    def apply_theme(self):
        s=Gtk.Settings.get_default(); mode=self.data.get('theme','system')
        try:
            r=discovery.run('xfconf-query','-c','xsettings','-p','/Net/ThemeName')
            if r.returncode==0 and r.stdout.strip(): self.system_theme=r.stdout.strip()
        except Exception: pass
        target=self.system_theme
        m=re.fullmatch(r'(Mint-[LY])(?:-Dark(?:er)?)?(-[A-Za-z]+)?',target)
        if mode!='system' and m:
            base,accent=m.groups(); candidate=base+('-Dark' if mode=='dark' else '')+(accent or '')
            if (Path('/usr/share/themes')/candidate/'gtk-3.0').is_dir(): target=candidate
        if mode=='system':
            s.reset_property('gtk-theme-name'); s.reset_property('gtk-application-prefer-dark-theme')
        else:
            s.set_property('gtk-theme-name',target); s.set_property('gtk-application-prefer-dark-theme',mode=='dark')
    def build(self):
        self.loading=True; self.baseline=None
        self.service_rows.clear()
        self.rendered_services.clear()
        if self.get_child(): self.remove(self.get_child())
        self.apply_theme(); tabs=Gtk.Notebook(); self.add(tabs)
        page=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        tabs.append_page(page,Gtk.Label(label=self.t('Profile','Profiles')))
        def add(w,expand=False): page.pack_start(w,expand,expand,0); return w
        self.active_label=add(Gtk.Label())
        self.profiles=add(Gtk.ComboBoxText()); self.profiles.append('',self.t('Nowy profil','New profile'))
        for name in sorted(self.data['profiles']): self.profiles.append(name,name)
        self.edit_status=Gtk.Label(xalign=0); self.new_edit_status=Gtk.Label(); self.name=Gtk.Entry()
        self.name.set_placeholder_text(self.t('Nazwa profilu','Profile name'))
        self.name_row=add(Gtk.Stack()); self.name_row.add_named(self.edit_status,'saved')
        row=Gtk.Box(spacing=8); row.pack_start(self.name,True,True,0); row.pack_start(self.new_edit_status,False,False,0); self.name_row.add_named(row,'new')
        self.power=add(Gtk.ComboBoxText())
        try: available=discovery.power_profiles()
        except Exception: available=[]
        self.labels={'performance':self.t('Wysoka wydajność','High performance'),'balanced':self.t('Zrównoważony','Balanced'),'power-saver':self.t('Oszczędzanie energii','Power saver')}
        for key,label in self.labels.items():
            if key in available: self.power.append(key,label)
        add(Gtk.Label(label=self.t('Katalog usług — dostępność i stan','Service catalog — availability and state')))
        scroll=add(Gtk.ScrolledWindow(),True); scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC); scroll.set_min_content_height(180); self.services=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8); scroll.add(self.services); scroll.set_overlay_scrolling(False); scroll.get_style_context().add_class("profile-services"); css=Gtk.CssProvider(); css.load_from_data(b".profile-services scrollbar.vertical, .profile-services scrollbar.vertical trough, .profile-services scrollbar.vertical slider { min-width: 21px; } "); Gtk.StyleContext.add_provider_for_screen(self.get_screen(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.status=add(Gtk.Label()); self.status.set_line_wrap(True)
        actions=add(Gtk.Box(spacing=8))
        for label,callback,attr in [(self.t('Usuń','Delete'),self.delete_profile,'delete_button'),(self.t('Cofnij zmiany','Revert changes'),self.revert_profile,'revert_button'),(self.t('Zapisz','Save'),self.save_profile,'save_button'),(self.t('Aktywuj','Activate'),self.activate_selected,'activate_button')]:
            button=Gtk.Button(label=label); button.connect('clicked',callback); actions.pack_start(button,True,True,0); setattr(self,attr,button)
        check=add(Gtk.Button(label=self.t('Sprawdź profil','Check profile'))); check.connect('clicked',self.check_profile)
        self.name.connect('changed',self.update_dirty); self.power.connect('changed',self.update_dirty); self.profiles.connect('changed',self.select_profile)
        prefs=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12); tabs.append_page(prefs,Gtk.Label(label=self.t('Ustawienia','Settings')))
        themes=Gtk.ComboBoxText()
        for key,pl,en in [('system','Systemowy','System'),('light','Jasny','Light'),('dark','Ciemny','Dark')]: themes.append(key,self.t(pl,en))
        themes.set_active_id(self.data.get('theme','system')); themes.connect('changed',lambda w:self.preference('theme',w.get_active_id())); prefs.pack_start(themes,False,False,0)
        languages=Gtk.ComboBoxText(); languages.append('pl','Polski'); languages.append('en','English'); languages.set_active_id(self.lang); languages.connect('changed',lambda w:self.preference('language',w.get_active_id())); prefs.pack_start(languages,False,False,0)
        tray=Gtk.CheckButton(label=self.t('Wyświetl ikonę obok zegara','Show system tray icon')); tray.set_active(self.data.get('tray',False)); tray.connect('toggled',lambda w:self.preference('tray',w.get_active())); prefs.pack_start(tray,False,False,0)
        autostart=Gtk.CheckButton(label=self.t('Uruchamiaj aplikację po zalogowaniu','Start application at login')); autostart.set_active(self.autostart_path().is_file()); autostart.connect('toggled',self.set_autostart); prefs.pack_start(autostart,False,False,0)
        password_toggle = Gtk.CheckButton(
            label=self.t('Chroń zmianę profilu hasłem', 'Require a password to apply profiles'),
        )
        password_toggle.set_active(profile_password.KEY in self.data)
        self.password_toggle_handler = password_toggle.connect('toggled', self.set_password_protection)
        prefs.pack_start(password_toggle, False, False, 0)
        about=Gtk.Label(label='Linux Mint XFCE Profile Manager\n'+self.t('Autor','Author')+': Krzysztof Wojciechowski\nMIT\n0.1.0 preview 20'); tabs.append_page(about,Gtk.Label(label=self.t('O programie','About')))
        self.profiles.set_active(0); self.loading=False; self.load_profile(''); self.show_all(); self.update_dirty(); self.update_active_label()
    def autostart_path(self): return storage.PATH.parent.parent/'autostart/linux-mint-xfce-profile-manager.desktop'
    def set_autostart(self,w):
        p=self.autostart_path()
        try:
            if w.get_active():
                p.parent.mkdir(parents=True,exist_ok=True); p.write_text('[Desktop Entry]\nType=Application\nName=Linux Mint XFCE Profile Manager\nExec=linux-mint-xfce-profile-manager\nTerminal=false\n',encoding='utf-8')
            else: p.unlink(missing_ok=True)
        except OSError as e: self.message(self.t('Błąd autostartu','Autostart error'),str(e),Gtk.MessageType.ERROR)
    def ask_profile_password(self, title, *, setup=False):
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True, destroy_with_parent=True)
        dialog.add_button(self.t('Anuluj', 'Cancel'), Gtk.ResponseType.CANCEL)
        dialog.add_button(self.t('OK', 'OK'), Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)
        labels = [self.t('Hasło profili', 'Profile password')]
        if setup:
            labels.append(self.t('Powtórz hasło', 'Confirm password'))
        entries = []
        for label in labels:
            entry = Gtk.Entry(visibility=False, max_length=profile_password.MAX_LENGTH)
            entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            prompt = Gtk.Label(xalign=0, use_underline=True, label=label)
            prompt.set_mnemonic_widget(entry)
            content.pack_start(prompt, False, False, 0)
            content.pack_start(entry, False, False, 0)
            entries.append(entry)
        entries[-1].set_activates_default(True)
        if setup:
            entries[0].connect('activate', lambda _entry: entries[1].grab_focus())
        dialog.show_all()
        entries[0].grab_focus()
        try:
            if dialog.run() != Gtk.ResponseType.OK:
                return None
            return tuple(entry.get_text() for entry in entries)
        finally:
            for entry in entries:
                entry.set_text('')
            dialog.destroy()

    def confirm_profile_password(self, title):
        entered = self.ask_profile_password(title)
        if entered is None:
            return False
        if profile_password.verify(entered[0], self.data[profile_password.KEY]):
            return True
        self.message(self.t('Nieprawidłowe hasło', 'Incorrect password'),
                     self.t('Spróbuj ponownie.', 'Try again.'), Gtk.MessageType.WARNING)
        return False

    def set_password_protection(self, toggle):
        key = profile_password.KEY
        try:
            if toggle.get_active():
                entered = self.ask_profile_password(self.t('Ustaw hasło profili', 'Set profile password'), setup=True)
                if entered is None:
                    return
                if not entered[0].strip() or entered[0] != entered[1]:
                    self.message(self.t('Sprawdź hasło', 'Check your password'),
                                 self.t('Wpisz to samo niepuste hasło w obu polach.',
                                        'Enter the same non-empty password in both fields.'), Gtk.MessageType.WARNING)
                    return
                new = copy.deepcopy(self.data)
                new[key] = profile_password.create(entered[0])
            else:
                if not self.confirm_profile_password(self.t('Podaj hasło, aby wyłączyć blokadę',
                                                             'Enter the password to turn off protection')):
                    return
                new = copy.deepcopy(self.data)
                del new[key]
            self.commit_data(new)
        finally:
            toggle.handler_block(self.password_toggle_handler)
            try:
                toggle.set_active(key in self.data)
            finally:
                toggle.handler_unblock(self.password_toggle_handler)

    def preference(self,key,value):
        if self.loading: return
        new=copy.deepcopy(self.data); new[key]=value
        if not self.commit_data(new): return
        if key=='theme': self.apply_theme(); self.update_dirty()
        elif key=='tray': self.update_tray()
        elif key=='language':
            name,power,draft=self.snapshot(); selected=self.selected; baseline=self.baseline; switch_base=dict(self.switch_baseline)
            self.lang=value; self.build(); self.loading=True; self.profiles.set_active_id(selected or ''); self.selected=selected; self.name.set_text(name); self.power.set_active_id(power or ''); self.draft=draft; self.baseline=baseline; self.switch_baseline=switch_base; self.loading=False; self.refresh(); self.update_dirty(); self.get_child().set_current_page(1); self.update_tray()
    def snapshot(self): return self.name.get_text(),self.power.get_active_id(),dict(self.draft)
    def dirty(self): return self.baseline is not None and self.snapshot()!=self.baseline
    def select_profile(self,*_):
        if self.loading: return
        target=self.profiles.get_active_id() or ''
        if not self.confirm_changes():
            self.loading=True; self.profiles.set_active_id(self.selected or ''); self.loading=False; return
        self.loading=True; self.profiles.set_active_id(target); self.loading=False; self.load_profile(target)
    def load_profile(self,target):
        self.loading=True; self.selected=target or ''; self.switch_baseline={}; p=self.data['profiles'].get(self.selected,{})
        self.draft=dict(p.get('services',{})); self.name.set_text(self.selected); desired=p.get('power')
        if not desired:
            try: desired=PowerBackend().read('power')
            except Exception: desired=None
        if not desired or not self.power.set_active_id(desired): self.power.set_active(-1)
        self.baseline=self.snapshot(); self.refresh(probe=False); self.loading=False; self.update_dirty()
    def update_dirty(self,*_):
        if self.loading or self.baseline is None: return
        dirty=self.dirty(); self.name_row.set_visible_child_name('saved' if self.selected else 'new')
        accent=None
        for key in ('theme_selected_bg_color','accent_bg_color','selected_bg_color'):
            found,c=self.edit_status.get_style_context().lookup_color(key)
            if found: accent='#{:02x}{:02x}{:02x}'.format(round(c.red*255),round(c.green*255),round(c.blue*255)); break
        def mark(s):
            s=GLib.markup_escape_text(s); return '<span foreground="'+accent+'">'+s+'</span>' if accent else s
        msg=mark(self.t('Niezapisane zmiany','Unsaved changes'))
        self.new_edit_status.set_markup(msg if dirty else '')
        self.edit_status.set_markup('<b>'+GLib.markup_escape_text(self.selected)+ (mark(' *') if dirty else '')+'</b> '+(msg if dirty else ''))
        self.save_button.set_sensitive(self.last_units is not None)
        self.revert_button.set_sensitive(dirty); self.delete_button.set_sensitive(bool(self.selected)); self.activate_button.set_sensitive(not dirty and self.can_activate(self.selected))
    def revert_profile(self,*_):
        if self.baseline is None: return
        self.loading=True; name,power,draft=self.baseline; self.name.set_text(name)
        if not self.power.set_active_id(power or ''): self.power.set_active(-1)
        self.draft=dict(draft); self.switch_baseline={}; self.refresh(probe=False); self.loading=False; self.update_dirty()
    def confirm_changes(self):
        if not self.dirty(): return True
        d=Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.NONE,text=self.t('Zapisać zmiany w profilu?','Save profile changes?'))
        for label,response in [(self.t('Anuluj','Cancel'),Gtk.ResponseType.CANCEL),(self.t('Odrzuć zmiany','Discard changes'),Gtk.ResponseType.REJECT),(self.t('Zapisz','Save'),Gtk.ResponseType.ACCEPT)]: d.add_button(label,response)
        a=d.run(); d.destroy()
        if a==Gtk.ResponseType.ACCEPT: return self.save_profile()
        if a==Gtk.ResponseType.REJECT: self.revert_profile(); return True
        return False
    def switch_changed(self,w,param,unit):
        if self.loading: return
        value=w.get_active(); original=self.baseline[2] if self.baseline else {}
        if unit not in original and value==self.switch_baseline.get(unit): self.draft.pop(unit,None)
        else: self.draft[unit]=value
        self.update_dirty()
    def refresh(self, *_, automatic=False, probe=True):
        if not automatic and self.last_units is not None:
            self.paint_services(self.last_units)
            if not probe:
                return
        if self.catalog_refreshing:
            self.catalog_refresh_pending |= not automatic and probe
            return
        self.catalog_refreshing = True
        if self.last_units is None:
            self.status.set_text(self.t('Odczytywanie usług…', 'Discovering services…'))

        def scan():
            try:
                units = service_backend.available_services()
                error = None
            except Exception as exc:
                units = None
                error = str(exc)
            GLib.idle_add(self.finish_refresh, units, error)

        Thread(target=scan, daemon=True).start()

    def finish_refresh(self, units, error):
        self.catalog_refreshing = False
        if self.closed:
            return False
        if self.catalog_refresh_pending:
            self.catalog_refresh_pending = False
            self.refresh(automatic=True)
        elif units is not None:
            first = self.last_units is None
            if first or units != self.last_units:
                self.paint_services(units)
                self.update_dirty()
            if first and self.status.get_text() == self.t('Odczytywanie usług…', 'Discovering services…'):
                self.status.set_text('')
        elif self.last_units is None:
            self.status.set_text(self.t('Błąd odczytu: ', 'Discovery error: ') + error)
        return False

    def paint_services(self, units):
        self.last_units = units
        self.switch_baseline = {
            unit: state == 'active' for unit, state in units.items()
            if unit in service_backend.PILOT and state in ('active', 'inactive')
        }
        for unit in self.service_rows.keys() - units.keys():
            row, *_ = self.service_rows.pop(unit)
            row.destroy()
            self.rendered_services.pop(unit)
        for index, (unit, state) in enumerate(units.items()):
            if unit not in self.service_rows:
                row = Gtk.Box(spacing=10)
                name = discovery.CANDIDATES[unit][self.lang == 'en']
                label = Gtk.Label(label=name, xalign=0)
                label.set_tooltip_text(unit + ' — ' + name)
                row.pack_start(label, True, True, 0)
                status = Gtk.Label()
                row.pack_start(status, False, False, 0)
                switch = Gtk.Switch()
                handler = switch.connect('notify::active', self.switch_changed, unit)
                row.pack_start(switch, False, False, 0)
                self.services.pack_start(row, False, False, 0)
                self.services.reorder_child(row, index)
                self.service_rows[unit] = row, status, switch, handler
                row.show_all()
            _, status, switch, handler = self.service_rows[unit]
            value = self.draft.get(unit, state == 'active')
            explicitly_set = unit in self.draft
            display = (state, value, explicitly_set)
            if self.rendered_services.get(unit) == display and switch.get_active() == value:
                continue
            self.rendered_services[unit] = display
            color = {'active': '#27843d', 'inactive': '#c33a3a'}.get(state, '#777777')
            text = {
                'active': self.t('Aktywna', 'Active'),
                'inactive': self.t('Nieaktywna', 'Inactive'),
                'not-installed': self.t('Brak instalacji', 'Not installed'),
                'masked': self.t('Zablokowana', 'Masked'),
                'unsupported': self.t('Niedostępne', 'Unavailable'),
                'unknown': self.t('Nieznany', 'Unknown'),
            }.get(state, state)
            if unit == USB and state in ('active', 'inactive'):
                text = self.t('Dozwolone', 'Allowed') if state == 'active' else self.t('Zablokowane', 'Blocked')
            if unit not in service_backend.PILOT and state in ('active', 'inactive'):
                text += self.t(' · odczyt', ' · read-only')
            status.set_markup('<span foreground="' + color + '">' + GLib.markup_escape_text(text) + '</span>')
            switch.handler_block(handler)
            try:
                switch.set_active(value)
            finally:
                switch.handler_unblock(handler)
            switch.set_sensitive(unit in self.switch_baseline)
            tooltip = None
            if state in ('not-installed', 'masked', 'unknown'):
                tooltip = self.t('Usługa niedostępna', 'Service unavailable')
            elif unit not in service_backend.PILOT:
                tooltip = self.t('Tylko odczyt — niezweryfikowana usługa', 'Read-only — service not validated')
            elif unit in self.switch_baseline and not explicitly_set:
                tooltip = self.t(
                    'Ustawienie nie jest jeszcze zapisane w profilu. Zapisz profil, aby je uwzględnić.',
                    'This setting is not yet saved in the profile. Save the profile to include it.',
                )
            switch.set_tooltip_text(tooltip)

    def auto_refresh(self):
        if self.get_visible():
            self.refresh(automatic=True)
            self.update_active_label()
        return True
    def can_activate(self,name):
        p=self.data['profiles'].get(name); return bool(p and service_backend.supported(p) and p.get('power') in self.labels)
    def update_active_label(self):
        name=self.data.get('last_power_profile'); p=self.data['profiles'].get(name,{})
        skipped = self.data.get('last_skipped_services', [])
        current = None
        try:
            backend = service_backend.ServiceBackend()
            current = backend.read('power')
            matches = self.can_activate(name) and p.get('power') == current
            if matches:
                expected = {key: 'active' if value else 'inactive'
                            for key, value in p.get('services', {}).items() if key not in skipped}
                matches = backend.read_many(expected) == expected
        except Exception:
            matches = False
        label = name if matches else self.t('brak potwierdzonego', 'none verified')
        if matches and skipped:
            label += self.t(' (częściowo zastosowany)', ' (partially applied)')
        self.active_label.set_text(self.t('Profil pracy: ','Work profile: ')+label+'\n'+self.t('Energia: ','Power: ')+self.labels.get(current,self.t('nieznany','unknown')))
    def skipped_details(self, skipped):
        reasons = {
            'not-installed': self.t('brak instalacji', 'not installed'),
            'no-device': self.t('brak obsługiwanego urządzenia', 'no supported device detected'),
            'start-conditions': self.t('niespełnione warunki startu', 'start conditions unmet'),
            'usb-not-supported': self.t('brak dostępnego sterownika USB', 'no manageable USB controller'),
        }
        return '\n'.join(
            f"{discovery.CANDIDATES[key][self.lang=='en']} ({reasons[reason]})"
            for key, reason in skipped.items()
        )
    def activate_selected(self,*_):
        if not self.dirty(): self.activate(self.selected)
    def input_warning(self, roles, restored=True):
        parts = []
        if 'keyboard' in roles:
            parts.append(self.t('Naciśnij klawisz na klawiaturze USB lub wbudowanej.', 'Press a key on the USB or built-in keyboard.'))
        if 'pointer' in roles:
            parts.append(self.t('Porusz myszą USB lub użyj gładzika albo ekranu dotykowego bez Bluetooth.', 'Use a USB mouse, touchpad or touchscreen that does not use Bluetooth.'))
        reason = self.t('Nie udało się potwierdzić, że po wyłączeniu pozostanie dostępna klawiatura i wskaźnik.',
                        'The program could not confirm that a keyboard and pointing device would remain available.')
        ending = self.t('Profil nie został zastosowany.', 'The profile was not applied.') if restored else self.t(
            'Profil nie został zastosowany. Sprawdź stan usług, bo nie udało się potwierdzić cofnięcia zmian.',
            'The profile was not applied. Check service status because restoration could not be verified.',
        )
        paragraphs = [reason, ' '.join(parts), ending]
        return '\n\n'.join(paragraph for paragraph in paragraphs if paragraph)
    def usb_input_warning(self, roles, restored=True):
        labels = {
            'keyboard': self.t('klawiatury', 'a keyboard'),
            'pointer': self.t('myszy, gładzika ani ekranu dotykowego', 'a mouse, touchpad or touchscreen'),
        }
        missing = self.t(' lub ', ' or ').join(labels[role] for role in roles)
        reason = self.t('Bez USB nie udało się potwierdzić dostępności {missing}.',
                        'Without USB, the application could not confirm access to {missing}.').format(missing=missing)
        ending = self.t('Profil nie został zastosowany oraz USB pozostało dostępne.',
                        'The profile was not applied and USB remained available.') if restored else self.t(
            'Nie udało się potwierdzić przywrócenia wszystkich ustawień.',
            'The application could not verify that all settings were restored.',
        )
        return reason + '\n\n' + ending

    def run_system_task(self, title, message, task):
        dialog = Gtk.Dialog(
            title=title, transient_for=self, modal=True, destroy_with_parent=True,
        )
        dialog.connect('delete-event', lambda *_: True)
        content = dialog.get_content_area()
        content.set_border_width(18)
        content.set_spacing(8)
        text = Gtk.Label(label=message,
                         xalign=0, wrap=True, max_width_chars=56)
        content.pack_start(text, False, False, 0)
        result = []

        def input_ready(transport):
            how = {
                'usb': self.t('bez USB', 'without USB'),
                'bluetooth': self.t('bez Bluetooth', 'without Bluetooth'),
                'usb-and-bluetooth': self.t('bez USB i Bluetooth', 'without USB or Bluetooth'),
            }[transport]
            text.set_text(self.t(
                'Teraz naciśnij klawisz i porusz myszą albo użyj gładzika lub ekranu dotykowego {how}. Masz 12 sekund.',
                'Now press a key and move a mouse or use a touchpad or touchscreen {how}. You have 12 seconds.',
            ).format(how=how))
            dialog.present()
            return False

        def finish(outcome):
            result.append(outcome)
            dialog.response(Gtk.ResponseType.OK)
            return False

        def work():
            try:
                outcome = task(lambda transport: GLib.idle_add(input_ready, transport))
            except Exception as exc:
                outcome = exc
            GLib.idle_add(finish, outcome)

        dialog.show_all()
        Thread(target=work, daemon=True).start()
        try:
            while not result:
                dialog.run()
            outcome = result[0]
        finally:
            dialog.destroy()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def run_activation_with_input_notice(self, command):
        def apply_profile(notify):
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                errors = []
                for line in process.stderr:
                    if line.startswith(INPUT_CHECK_PREFIX):
                        transport = line.removeprefix(INPUT_CHECK_PREFIX).strip()
                        if transport in {'usb', 'bluetooth', 'usb-and-bluetooth'}:
                            notify(transport)
                            continue
                    errors.append(line)
                stdout = process.stdout.read()
                return subprocess.CompletedProcess(command, process.wait(), stdout, ''.join(errors))

        return self.run_system_task(
            self.t('Aktywowanie profilu', 'Applying profile'),
            self.t('Oczekiwanie na autoryzację i zastosowanie profilu…',
                   'Waiting for authorization and applying the profile…'),
            apply_profile,
        )

    def inspect_activation(self, profile):
        backend = service_backend.ServiceBackend()
        plan = service_backend.prepare_activation(profile, backend, skip_unavailable=True)
        services = profile['services']
        usb_off = services.get(USB) is False and USB not in plan.skipped and backend.read(USB) == 'active'
        bluetooth_off = services.get('bluetooth-radio') is False and backend.read('bluetooth-radio') == 'active'
        input_notice = usb_off or (bluetooth_off and
                                   any(device.bus in {'bluetooth', 'unknown'} for device in backend.input_devices()))
        return usb_off, input_notice

    def activate(self,name):
        if not self.can_activate(name): return
        p=self.data['profiles'][name]
        try:
            if profile_password.KEY in self.data and not self.confirm_profile_password(
                self.t('Podaj hasło, aby aktywować profil', 'Enter the password to apply the profile'),
            ):
                return
            self.status.set_text('')
            usb_off, input_notice = self.run_system_task(
                self.t('Sprawdzanie profilu', 'Checking profile'),
                self.t('Sprawdzanie stanu usług…', 'Checking service state…'),
                lambda _notify: self.inspect_activation(p),
            )
            if p['services']:
                details = self.t('Zmiany mogą przerwać drukowanie, połączenia sieciowe i dostęp do urządzeń.',
                                 'Changes may interrupt printing, network connections and device access.')
                if p['services'].get('lan-connection') is False or p['services'].get('wifi-radio') is False:
                    details += '\n\n' + self.t('Jeśli ten komputer zapewnia internet innym urządzeniom, sprawdź, czy mogą korzystać z innego połączenia.',
                                                'If this computer provides internet access to other devices, check that they have another connection.')
                if usb_off:
                    details += '\n\n' + self.t(
                        'USB zablokuje nowe połączenia. Podłączone dyski i inne urządzenia będą działać do odpięcia.',
                        'USB will block new connections. Connected drives and other devices will keep working until unplugged.',
                    )
                if not self.confirm(self.t('Zastosować profil?', 'Apply profile?'), details):
                    return
            request = json.dumps({'power': p['power'], 'services': p['services'], 'skip_unavailable': True})
            command = ['/usr/bin/pkexec', '/usr/lib/linux-mint-xfce-profile-manager/activate-helper', request]
            if input_notice:
                result = self.run_activation_with_input_notice(command)
            else:
                result = self.run_system_task(
                    self.t('Aktywowanie profilu', 'Applying profile'),
                    self.t('Oczekiwanie na autoryzację i zastosowanie profilu…',
                           'Waiting for authorization and applying the profile…'),
                    lambda _notify: subprocess.run(command, capture_output=True, text=True),
                )
            if result.returncode:
                error = result.stderr.strip()
                try:
                    report = json.loads(error)
                except ValueError:
                    report = None
                if isinstance(report, dict) and report.get('error') == 'usb-input-safety':
                    raise UsbInputSafetyError(report['roles'], restored=report['restored'])
                if isinstance(report, dict) and report.get('error') == 'input-safety':
                    raise InputSafetyError(report['roles'], restored=report['restored'])
                raise RuntimeError(error or self.t('Anulowano autoryzację lub aktywacja nie powiodła się.','Authorization cancelled or activation failed.'))
            skipped = json.loads(result.stdout)['skipped']
            details = self.skipped_details(skipped)
            new = copy.deepcopy(self.data)
            new['last_power_profile'] = name
            if skipped:
                new['last_skipped_services'] = list(skipped)
            else:
                new.pop('last_skipped_services', None)
            saved = self.commit_data(new)
        except UsbInputSafetyError as exc:
            self.show_window()
            self.message(self.t('USB pozostaje włączone', 'USB stays on'),
                         self.usb_input_warning(exc.roles, exc.restored), Gtk.MessageType.WARNING)
            self.update_active_label()
            return
        except InputSafetyError as exc:
            self.show_window()
            self.message(self.t('Bluetooth pozostaje włączony', 'Bluetooth stays on'),
                         self.input_warning(exc.roles, exc.restored), Gtk.MessageType.WARNING)
            self.update_active_label()
            return
        except Exception as e:
            self.show_window(); self.message(self.t('Błąd aktywacji','Activation error'),str(e),Gtk.MessageType.ERROR); self.update_active_label(); return
        self.refresh()
        self.update_active_label()
        if not saved:
            self.status.set_text(self.t('System zmieniony; zapis profilu nie powiódł się.','System changed; profile save failed.'))
        elif skipped:
            title = self.t('Profil częściowo zastosowany. Pominięto:', 'Profile partially applied. Skipped:')
            self.status.set_text(title)
            self.message(title, details)
        else:
            self.status.set_text(self.t('Profil zastosowany.', 'Profile applied.'))
    def check_profile(self,*_):
        profile = {'power': self.power.get_active_id(), 'services': dict(self.draft)}

        def inspect(_notify):
            backend = service_backend.ServiceBackend()
            activation = service_backend.prepare_activation(profile, backend, skip_unavailable=True)
            states = backend.read_many([change.key for change in activation.changes])
            return activation, states

        try:
            activation, states = self.run_system_task(
                self.t('Sprawdzanie profilu', 'Checking profile'),
                self.t('Sprawdzanie stanu usług…', 'Checking service state…'),
                inspect,
            )
            detail = '\n'.join(c.key + ': ' + states[c.key] + ' → ' + c.value for c in activation.changes)
            if activation.skipped:
                detail += '\n\n' + self.t('Do pominięcia:', 'Will be skipped:') + '\n' + self.skipped_details(activation.skipped)
            not_saved = self.switch_baseline.keys() - self.draft.keys()
            if not_saved:
                labels = sorted(discovery.CANDIDATES[unit][self.lang == 'en'] for unit in not_saved)
                detail += '\n\n' + self.t(
                    'Ustawienia jeszcze niezapisane w profilu:',
                    'Settings not yet saved in the profile:',
                ) + '\n' + ', '.join(labels)
            title = self.t('Wstępna kontrola zakończona','Preliminary check complete')
        except UsbInputSafetyError as exc:
            title = self.t('Nie można wyłączyć USB', 'USB cannot be turned off')
            detail = self.usb_input_warning(exc.roles)
        except InputSafetyError as exc:
            title = self.t('Nie można wyłączyć Bluetooth', 'Bluetooth cannot be turned off')
            detail = self.input_warning(exc.roles)
        except Exception as e: title=self.t('Wymagana dalsza kontrola','Further review required'); detail=str(e)
        self.message(title,detail+'\n\n'+self.t('Test tylko do odczytu.','Read-only test.'))
    def delete_profile(self,*_):
        if not self.selected or not self.confirm(self.t('Usunąć profil?','Delete profile?'),self.selected): return
        new=copy.deepcopy(self.data); del new['profiles'][self.selected]
        if new.get('last_power_profile')==self.selected:
            new.pop('last_power_profile',None)
            new.pop('last_skipped_services',None)
        if self.commit_data(new): self.build(); self.update_tray()
    def save_profile(self,*_):
        if self.last_units is None:
            return False
        name=self.name.get_text().strip(); power=self.power.get_active_id()
        if not power or not name or (name in self.data['profiles'] and name!=self.selected): self.status.set_text(self.t('Podaj unikalną nazwę i wybierz energię.','Enter a unique name and select power.')); return False
        new = copy.deepcopy(self.data)
        profile = {'power': power, 'services': {**self.switch_baseline, **self.draft}}
        if new.get('last_power_profile') == self.selected and new['profiles'].get(name) != profile:
            new.pop('last_power_profile', None)
            new.pop('last_skipped_services', None)
        new['profiles'][name] = profile
        if not self.commit_data(new): return False
        self.build(); self.profiles.set_active_id(name); self.update_tray(); return True
    def update_tray(self):
        if self.data.get('tray',False) and Indicator is not None:
            if self.tray is None: self.tray=Indicator.Indicator.new('linux-mint-xfce-profile-manager','preferences-system',Indicator.IndicatorCategory.APPLICATION_STATUS)
            menu=Gtk.Menu(); heading=Gtk.MenuItem(label=self.t('Profile — test aktywacji','Profiles — activation pilot')); heading.set_sensitive(False); menu.append(heading)
            for name in sorted(self.data['profiles']):
                item=Gtk.MenuItem(label=name); item.set_sensitive(self.can_activate(name)); item.connect('activate',lambda w,n=name:self.activate(n)); menu.append(item)
            menu.append(Gtk.SeparatorMenuItem())
            for label,fn in [(self.t('Otwórz program','Open application'),self.show_window),(self.t('Zakończ','Quit'),self.quit_app)]:
                item=Gtk.MenuItem(label=label); item.connect('activate',fn); menu.append(item)
            menu.show_all(); self.tray.set_menu(menu); self.tray.set_status(Indicator.IndicatorStatus.ACTIVE)
        elif self.tray is not None: self.tray.set_status(Indicator.IndicatorStatus.PASSIVE)
    def show_window(self,*_): self.get_child().set_current_page(0); self.show_all(); self.update_dirty(); self.deiconify(); self.present(); self.refresh(); self.update_active_label()
    def on_close(self,*_):
        if not self.confirm_changes(): return True
        if self.tray is not None and self.data.get('tray',False): self.hide(); return True
        return False
    def quit_app(self,*_):
        if self.confirm_changes():
            if self.tray is not None: self.tray.set_status(Indicator.IndicatorStatus.PASSIVE)
            self.destroy()

class Application(Gtk.Application):
    def __init__(self): super().__init__(application_id='io.github.ykrisw.LinuxMintXFCEProfileManager',flags=Gio.ApplicationFlags.FLAGS_NONE)
    def do_activate(self):
        if self.get_windows(): self.get_windows()[0].show_window(); return
        try: Window(self).present()
        except Exception as exc:
            d=Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR,buttons=Gtk.ButtonsType.CLOSE,text='Linux Mint XFCE Profile Manager'); d.format_secondary_text(str(exc)); d.run(); d.destroy(); self.quit()
if __name__=='__main__': Application().run(None)
