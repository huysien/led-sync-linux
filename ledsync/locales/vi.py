# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Vietnamese (Tiếng Việt) translations. Keys are the English source strings."""

TRANSLATIONS = {
    # --- languages / general
    'System default': 'Theo hệ thống',
    'Language': 'Ngôn ngữ',
    'Menu': 'Menu',
    'OK': 'OK',
    'Off': 'Tắt',

    # --- window, sidebar, status
    'Sync': 'Đồng bộ',
    'Devices': 'Thiết bị',
    'Built-in effects only': 'Chỉ hiệu ứng có sẵn',
    'On · {n} devices': 'Đang bật · {n} thiết bị',
    'Restart all effects from the beginning, together':
        'Chạy lại mọi hiệu ứng từ đầu, cùng lúc',
    'Starting': 'Đang khởi động',
    'Starting OpenRGB…': 'Đang khởi động OpenRGB…',
    'Waiting for OpenRGB…': 'Đang chờ OpenRGB…',
    'Connected to OpenRGB · {n} devices': 'Đã kết nối OpenRGB · {n} thiết bị',
    'No devices yet': 'Chưa có thiết bị',

    # --- Sync page
    'Checked devices share one effect, with colors streamed directly. When off, every device runs its own effect':
        'Các thiết bị được chọn dùng chung một hiệu ứng, màu được gửi trực tiếp. '
        'Khi tắt, mỗi thiết bị chạy hiệu ứng riêng của nó',
    'Sync effect': 'Hiệu ứng đồng bộ',
    'Devices following Sync': 'Thiết bị theo Đồng bộ',
    "Unchecked devices run their own effect (set on the device's page)":
        'Thiết bị không được chọn sẽ chạy hiệu ứng riêng (chỉnh trong trang của thiết bị)',
    'Advanced': 'Nâng cao',
    'Frames per second': 'Khung hình/giây',
    'Higher is smoother but sends more commands': 'Cao hơn thì mượt hơn nhưng gửi lệnh nhiều hơn',
    'Graphics card updates (fps)': 'Tốc độ cập nhật card đồ họa (khung/giây)',
    'Each update costs ~9 ms of CPU in the amdgpu driver. Lower = lighter':
        'Mỗi lần cập nhật tốn khoảng 9 ms CPU trong driver amdgpu. Thấp hơn thì nhẹ máy hơn',

    # --- effect editors
    'Effect': 'Hiệu ứng',
    'Built-in effect': 'Hiệu ứng có sẵn',
    'Number of colors': 'Số màu',
    'Color': 'Màu',
    'Color {n}': 'Màu {n}',
    'Speed': 'Tốc độ',
    'Brightness': 'Độ sáng',
    'Wave length (LEDs)': 'Độ dài sóng (số LED)',
    'LEDs for one full rainbow; about one fan is 8–24': 'Số LED cho một vòng cầu vồng; một quạt khoảng 8–24 LED',

    # --- effects
    'Static color': 'Màu tĩnh',
    'Breathing': 'Thở',
    'Flashing': 'Nhấp nháy',
    'Spectrum cycle (one color at a time)': 'Chuyển màu cầu vồng (cùng một màu)',
    'Color shift (between chosen colors)': 'Chuyển giữa các màu đã chọn',
    'Rainbow wave': 'Sóng cầu vồng',

    # --- device types
    'Graphics card': 'Card đồ họa',
    'RAM': 'RAM',
    'Motherboard': 'Bo mạch chủ',
    'Keyboard': 'Bàn phím',
    'Mouse': 'Chuột',
    'Cooler': 'Tản nhiệt',
    'LED strip': 'Dải LED',
    'Case': 'Vỏ case',

    # --- device page
    'Running': 'Đang chạy',
    'Follow Sync': 'Theo Đồng bộ',
    'Own effect': 'Hiệu ứng riêng',
    "Used when this device isn't following Sync, or Sync is off":
        'Dùng khi thiết bị không theo Đồng bộ, hoặc khi Đồng bộ đang tắt',
    'Type': 'Loại',
    'Built-in device effect (no CPU cost)': 'Hiệu ứng có sẵn trên thiết bị (không tốn CPU)',
    'Software effect (rendered by LED Sync)': 'Hiệu ứng phần mềm (LED Sync tự tính màu)',
    'Mimic Sync': 'Bắt chước Đồng bộ',
    'Own effect is not in use': 'Hiệu ứng riêng đang không được dùng',
    'This device follows Sync, so change speed, color and brightness on the Sync page. Turn off “Follow Sync” to use the effect below.':
        'Thiết bị này đang theo Đồng bộ, nên hãy chỉnh tốc độ, màu và độ sáng ở trang Đồng bộ. '
        'Tắt “Theo Đồng bộ” để dùng hiệu ứng bên dưới.',
    'This device mimics Sync, so change speed, color and brightness on the Sync page. Turn off “Mimic Sync” to use the effect below.':
        'Thiết bị này đang bắt chước Đồng bộ, nên hãy chỉnh tốc độ, màu và độ sáng ở trang Đồng '
        'bộ. Tắt “Bắt chước Đồng bộ” để dùng hiệu ứng bên dưới.',
    'While Sync is on, switch to the built-in effect closest to the Sync effect. Matches type, color and speed, but not frame by frame':
        'Khi Đồng bộ bật, chuyển sang hiệu ứng có sẵn giống hiệu ứng Đồng bộ nhất. '
        'Khớp kiểu, màu và tốc độ, nhưng không khớp từng khung hình',
    "This device can't take streamed colors. Every effect change is saved to its flash memory (written once you stop adjusting for 1 second)":
        'Thiết bị này không nhận màu gửi trực tiếp được. Mỗi lần đổi hiệu ứng sẽ được lưu vào '
        'bộ nhớ flash của thiết bị (ghi sau khi bạn ngừng chỉnh 1 giây)',

    # --- per-device status
    'Following Sync': 'Theo Đồng bộ',
    'Software effect': 'Hiệu ứng phần mềm',
    'Mimicking Sync: {effect}': 'Bắt chước Đồng bộ: {effect}',
    'Built-in: {effect}': 'Có sẵn: {effect}',
    'built-in {effect}': 'hiệu ứng có sẵn {effect}',
    'Uses each device’s own built-in effect': 'Dùng hiệu ứng có sẵn của từng thiết bị',
    'Every device draws this effect itself, along its real LED layout, at its own speed (most devices don’t accept a speed for it). Brightness applies to all of them; the preview is only an approximation.':
        'Mỗi thiết bị tự vẽ hiệu ứng này theo đúng bố cục LED thật và tốc độ riêng của nó (đa '
        'số thiết bị không nhận thông số tốc độ cho hiệu ứng này). Độ sáng áp dụng cho tất cả; '
        'ô xem trước chỉ mang tính minh họa.',
    '(applying…)': '(đang áp dụng…)',
    '{fps} fps · {ms} ms': '{fps} khung/giây · {ms} ms',
    'write errors ({n})': 'lỗi gửi lệnh ({n})',

    # --- tray
    'Open LED Sync': 'Mở LED Sync',
    'Turn Sync off': 'Tắt Đồng bộ',
    'Turn Sync on': 'Bật Đồng bộ',
    'Restart effects': 'Chạy lại hiệu ứng',
    'Quit': 'Thoát',

    # --- updates
    'Check for Updates…': 'Kiểm tra cập nhật…',
    'Checking for updates…': 'Đang kiểm tra cập nhật…',
    'Could not check for updates': 'Không kiểm tra được cập nhật',
    'No release has been published yet.': 'Chưa có bản phát hành nào.',
    'LED Sync {version} is up to date.': 'LED Sync {version} đã là bản mới nhất.',
    'Update Available': 'Có bản cập nhật',
    'Version {new} is available. You have {current}.':
        'Đã có phiên bản {new}. Bạn đang dùng {current}.',
    'This copy was not installed from the .deb package. Update it with git pull and ./install.sh, or install the .deb from the release page.':
        'Bản này không được cài từ gói .deb. Hãy cập nhật bằng git pull và ./install.sh, '
        'hoặc cài gói .deb từ trang phát hành.',
    'Later': 'Để sau',
    'Open Release Page': 'Mở trang phát hành',
    'Install': 'Cài đặt',
    'Downloading {file}…': 'Đang tải {file}…',
    'Update failed': 'Cập nhật thất bại',
    'Could not start the installer: {error}': 'Không chạy được trình cài đặt: {error}',
    'Unexpected error: {error}': 'Lỗi không mong muốn: {error}',
    'Update Installed': 'Đã cài bản cập nhật',
    'LED Sync {version} is installed. Restart LED Sync to use the new version; the lights pause for a few seconds while it restarts.':
        'Đã cài LED Sync {version}. Khởi động lại LED Sync để dùng bản mới; '
        'đèn sẽ tạm dừng vài giây trong lúc khởi động lại.',
    'Restart Now': 'Khởi động lại ngay',
    'Update cancelled.': 'Đã hủy cập nhật.',
    'The installer exited with code {code}.': 'Trình cài đặt kết thúc với mã lỗi {code}.',
    'This release has no .deb package attached.': 'Bản phát hành này không có gói .deb.',
    'Refusing to download from an unexpected address.': 'Từ chối tải từ một địa chỉ lạ.',
    'Downloaded file does not match the published checksum.':
        'File tải về không khớp với mã kiểm tra đã công bố.',
    'Unexpected response from GitHub.': 'GitHub trả về dữ liệu không mong muốn.',
    'GitHub rate limit reached, try again later.':
        'Đã vượt giới hạn truy vấn GitHub, hãy thử lại sau.',
    'GitHub returned HTTP {code}.': 'GitHub trả về mã HTTP {code}.',
    'Cannot reach GitHub: {reason}': 'Không kết nối được GitHub: {reason}',
    'Download failed: {reason}': 'Tải về thất bại: {reason}',

    # --- About
    'About LED Sync': 'Giới thiệu LED Sync',
    'Synchronized RGB lighting across all devices on Linux, on top of the OpenRGB SDK server.':
        'Đồng bộ đèn RGB trên mọi thiết bị trong Linux, chạy trên nền OpenRGB SDK server.',
    'Unofficial project, not affiliated with any hardware vendor or the OpenRGB project. Device protocols are undocumented; use at your own risk. NO WARRANTY.':
        'Dự án không chính thức, không liên kết với hãng phần cứng nào hay dự án OpenRGB. '
        'Giao thức thiết bị không có tài liệu chính thức; bạn tự chịu rủi ro khi sử dụng. '
        'KHÔNG CÓ BẢO HÀNH.',
    'Device protocols': 'Giao thức thiết bị',
    'Trademarks': 'Nhãn hiệu',
    '“Gigabyte”, “AORUS”, “RGB Fusion”, “Keychron”, “Logitech”, “LIGHTSYNC” and other product names are trademarks of their respective owners, used only to identify compatible hardware.':
        '“Gigabyte”, “AORUS”, “RGB Fusion”, “Keychron”, “Logitech”, “LIGHTSYNC” và các tên sản phẩm '
        'khác là nhãn hiệu của chủ sở hữu tương ứng, chỉ được dùng để chỉ phần cứng tương thích.',

    # --- OpenRGB setup
    'OpenRGB is not installed': 'Chưa cài OpenRGB',
    'OpenRGB is not installed. LED Sync needs it for the motherboard, RAM and most other devices.':
        'Chưa cài OpenRGB. LED Sync cần nó để điều khiển bo mạch chủ, RAM và hầu hết thiết bị khác.',
    'OpenRGB cannot reach your devices yet: device access rules or the i2c-dev module are missing.':
        'OpenRGB chưa truy cập được thiết bị: còn thiếu quy tắc truy cập thiết bị hoặc module i2c-dev.',
    'Set Up…': 'Thiết lập…',
    'Set Up': 'Thiết lập',
    'Set Up OpenRGB': 'Thiết lập OpenRGB',
    'Cancel': 'Hủy',
    'LED Sync will download OpenRGB {version} ({size} MB) from codeberg.org, check it against a known checksum and keep it in your home folder. Then it installs OpenRGB’s device access rules and loads the i2c-dev module; you will be asked for your password once.':
        'LED Sync sẽ tải OpenRGB {version} ({size} MB) từ codeberg.org, đối chiếu với mã kiểm tra '
        'đã biết và lưu trong thư mục cá nhân của bạn. Sau đó cài quy tắc truy cập thiết bị của '
        'OpenRGB và nạp module i2c-dev; bạn sẽ được hỏi mật khẩu một lần.',
    'Prefer your distribution’s package? Install it (for example sudo apt install openrgb) and restart LED Sync. Older OpenRGB versions may not support all devices.':
        'Muốn dùng gói của bản phân phối? Hãy cài nó (ví dụ sudo apt install openrgb) rồi khởi '
        'động lại LED Sync. Các bản OpenRGB cũ có thể không hỗ trợ đủ thiết bị.',
    'OpenRGB was found ({where}). LED Sync will install its device access rules and load the i2c-dev module; you will be asked for your password.':
        'Đã tìm thấy OpenRGB ({where}). LED Sync sẽ cài quy tắc truy cập thiết bị của nó và nạp '
        'module i2c-dev; bạn sẽ được hỏi mật khẩu.',
    'OpenRGB is installed and set up. Starting it…': 'OpenRGB đã được cài và thiết lập. Đang khởi động…',
    'OpenRGB {version} installed by LED Sync': 'OpenRGB {version} do LED Sync cài',
    'OpenRGB {version} bundled with LED Sync': 'OpenRGB {version} đi kèm LED Sync',
    'OpenRGB udev rules (device access without root)':
        'quy tắc udev của OpenRGB (truy cập thiết bị không cần root)',
    'the i2c-dev kernel module (RAM, motherboard and GPU over I2C)':
        'module nhân i2c-dev (RAM, bo mạch chủ và card đồ họa qua I2C)',
    'Setting up OpenRGB…': 'Đang thiết lập OpenRGB…',
    'Downloading OpenRGB… {pct}%': 'Đang tải OpenRGB… {pct}%',
    'Unpacking OpenRGB…': 'Đang giải nén OpenRGB…',
    'Waiting for your password…': 'Đang chờ bạn nhập mật khẩu…',
    'Setup cancelled.': 'Đã hủy thiết lập.',
    'The setup step exited with code {code}.': 'Bước thiết lập kết thúc với mã lỗi {code}.',
    'OpenRGB setup failed': 'Thiết lập OpenRGB thất bại',
    'OpenRGB is set up. Detecting devices…': 'Đã thiết lập OpenRGB. Đang dò thiết bị…',
    'Could not unpack OpenRGB: {error}': 'Không giải nén được OpenRGB: {error}',
    'OpenRGB did not produce udev rules.': 'OpenRGB không tạo được quy tắc udev.',
    'The downloaded OpenRGB does not match the expected checksum.':
        'File OpenRGB tải về không khớp với mã kiểm tra mong đợi.',

    # --- LED count
    'LED count': 'Số LED',
    'Headers can’t report how many LEDs are attached, so LED Sync starts empty ones at {n}. Raise it if a long chain is only partly lit; extra LEDs are ignored. Set 0 for a header with nothing on it.':
        'Cổng ARGB không báo được số LED đang cắm, nên LED Sync tự đặt {n} cho cổng đang để trống. '
        'Tăng lên nếu một dãy quạt dài chỉ sáng một phần; LED dư sẽ được bỏ qua. Đặt 0 cho cổng '
        'không cắm gì.',

    # Lights on/off (CLI, tray, Sync page)
    'Lights': 'Đèn',
    'Lights on': 'Đã bật đèn',
    'Lights off': 'Đã tắt đèn',
    'Lights: on': 'Đèn: đang bật',
    'Lights: off': 'Đèn: đang tắt',
    'Turn lights off': 'Tắt đèn',
    'Turn lights on': 'Bật đèn',
    'Off turns the LEDs of every device off. From a terminal: led-sync off / led-sync on':
        'Tắt để tắt LED của mọi thiết bị. Từ terminal: led-sync off / led-sync on',
    '(LED Sync is not running)': '(LED Sync đang không chạy)',
    'LED Sync is not running: setting the devices directly…':
        'LED Sync đang không chạy: đặt trực tiếp cho các thiết bị…',
    'Devices run their built-in effects; start LED Sync to stream again.':
        'Các thiết bị chạy hiệu ứng có sẵn; mở LED Sync để đồng bộ lại.',
    'The running LED Sync does not support this command; restart it or update it ({error}).':
        'LED Sync đang chạy không hỗ trợ lệnh này; hãy khởi động lại hoặc cập nhật ({error}).',
    'Timed out waiting for some devices ({status}).':
        'Hết thời gian chờ một số thiết bị ({status}).',
}
