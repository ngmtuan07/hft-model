/* Fake libudev.so.1 for the Vivado container (see Dockerfile.vivado): every scan finds no devices.
 * Implements exactly the functions Vivado 2023.2's libXil_lmgr11.so looks up with dlsym. */
#include <stddef.h>

static int dummy;
void *udev_new(void) { return &dummy; }
void *udev_unref(void *u) { (void)u; return NULL; }
void *udev_enumerate_new(void *u) { (void)u; return &dummy; }
void *udev_enumerate_unref(void *e) { (void)e; return NULL; }
int udev_enumerate_scan_devices(void *e) { (void)e; return 0; }
void *udev_enumerate_get_list_entry(void *e) { (void)e; return NULL; }
void *udev_list_entry_get_next(void *l) { (void)l; return NULL; }
const char *udev_list_entry_get_name(void *l) { (void)l; return NULL; }
const char *udev_list_entry_get_value(void *l) { (void)l; return NULL; }
void *udev_device_new_from_syspath(void *u, const char *p) { (void)u; (void)p; return NULL; }
void *udev_device_unref(void *d) { (void)d; return NULL; }
const char *udev_device_get_devnode(void *d) { (void)d; return NULL; }
const char *udev_device_get_devpath(void *d) { (void)d; return NULL; }
const char *udev_device_get_devtype(void *d) { (void)d; return NULL; }
const char *udev_device_get_subsystem(void *d) { (void)d; return NULL; }
const char *udev_device_get_sysname(void *d) { (void)d; return NULL; }
const char *udev_device_get_sysnum(void *d) { (void)d; return NULL; }
const char *udev_device_get_syspath(void *d) { (void)d; return NULL; }
void *udev_device_get_devlinks_list_entry(void *d) { (void)d; return NULL; }
void *udev_device_get_properties_list_entry(void *d) { (void)d; return NULL; }
