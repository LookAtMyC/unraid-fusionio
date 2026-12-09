###2026.12.09
- Security: the plugin now has the SHA-256 checksum of the driver for every supported Unraid kernel built in. A downloaded driver is loaded only if it matches, and a kernel that is not listed gets no driver.
- The driver cached on the flash drive is checked again at every boot.
- After an Unraid update, update this plugin as well: each new Unraid kernel comes with a plugin update that adds its checksum.
- Your own driver builds go in /boot/config/plugins/fusionio/local/.

###2026.11.27a
- Fix: cards set to "Array / pool" were not switched at boot, so the pool disk was missing after a restart.

###2026.11.27
- First release.
- Loads the community iomemory-vsl (VSL3) driver for Fusion-io / SanDisk ioDrive, ioDrive2, ioScale and ioScale2 cards.
- New "Fusion-io Devices" section on the Main page: card health, mount/unmount, auto mount, format.
- Per card "Array / pool" switch: shows the card as a normal disk so it can be used in the array or a pool.
- Dashboard tile with temperature, power and usage of each card.
