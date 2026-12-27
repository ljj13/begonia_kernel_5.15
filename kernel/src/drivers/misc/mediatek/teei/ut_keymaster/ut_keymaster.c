/*
 * Copyright (c) 2015-2019, MICROTRUST Incorporated
 * All Rights Reserved.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * version 2 as published by the Free Software Foundation.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 */

#include <linux/begonia_android_io.h>
#include <linux/kernel.h>
#include <linux/platform_device.h>
#include <linux/module.h>
#include <linux/types.h>
#include <linux/fs.h>
#include <linux/errno.h>
#include <linux/mm.h>
#include <linux/sched.h>
#include <linux/init.h>
#include <linux/cdev.h>
#include <linux/io.h>
#include <linux/uaccess.h>
#include <asm/cacheflush.h>
#include <linux/semaphore.h>
#include <linux/slab.h>
#include <linux/vmalloc.h>
#include <teei_ioc.h>
#include <utdriver_macro.h>
#include "../tz_driver/include/teei_id.h"
#include "../tz_driver/include/nt_smc_call.h"
#include "../tz_driver/include/teei_keymaster.h"
#include "../tz_driver/include/teei_client_main.h"

#define IMSG_TAG "[ut_km]"
#include <imsg_log.h>

#define KEYMASTER_DRIVER_ID		101
#define KEYMASTER_MAJOR			254
#define KEYMASTER_SIZE			(128 * 1024)
#define DEV_NAME			"ut_keymaster"


static struct class *driver_class;
static dev_t devno;
struct semaphore keymaster_api_lock;

struct keymaster_dev {
	struct cdev cdev;
	struct semaphore sem;
};
static struct keymaster_dev km_storage;
static struct keymaster_dev *keymaster_devp;

int keymaster_open(struct inode *inode, struct file *filp)
{

	IMSG_DEBUG("!!!!!microtrust kernel open keymaster dev operation!!!\n");

	filp->private_data = smp_load_acquire(&keymaster_devp);
	if (filp->private_data)
		return begonia_io_result(BIO_KM_OPEN, 0);
	else {
		IMSG_ERROR("microtrust keymaster_devp is NULL\n");
		return begonia_io_result(BIO_KM_OPEN, -ENODEV);
	}
}

int keymaster_release(struct inode *inode, struct file *filp)
{
	filp->private_data = NULL;
	return 0;
}
static long keymaster_ioctl(struct file *filp,
				unsigned int cmd, unsigned long arg)
{

	if (down_interruptible(&keymaster_api_lock))
		return -ERESTARTSYS;

	switch (cmd) {

	case CMD_KM_MEM_CLEAR:
		IMSG_DEBUG("microtrust keymaster mem clear.\n");
		break;
	case CMD_KM_MEM_SEND:
		if (begonia_io_result(BIO_KM_SEND,
				       send_keymaster_command((void *)arg, KEYMASTER_SIZE) ? -EFAULT : 0)) {
			IMSG_ERROR("keymaster transfer_data failed.\n");
			up(&keymaster_api_lock);
			return -EFAULT;
		}
		break;
	case CMD_KM_NOTIFY_UTD:
		complete(&boot_decryto_lock);
		break;

	default:
		up(&keymaster_api_lock);
		return -EINVAL;
	}

	up(&keymaster_api_lock);
	return 0;
}
static ssize_t keymaster_read(struct file *filp, char __user *buf,
		size_t size, loff_t *ppos)
{
	int ret = 0;
	return ret;
}

static ssize_t keymaster_write(struct file *filp, const char __user *buf,
		size_t size, loff_t *ppos)
{
	return 0;
}

static loff_t keymaster_llseek(struct file *filp, loff_t offset, int orig)
{
	return 0;
}


static const struct file_operations keymaster_fops = {
	.owner = THIS_MODULE,
	.llseek = keymaster_llseek,
	.read = keymaster_read,
	.write = keymaster_write,
	.unlocked_ioctl = keymaster_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl = compat_ptr_ioctl,
#endif
	.open = keymaster_open,
	.release = keymaster_release,
};

static int km_register(void)
{
	struct device *node;
	int ret;

	TZ_SEMA_INIT_0(&keymaster_api_lock);
	TZ_SEMA_INIT_1(&km_storage.sem);
	ret = alloc_chrdev_region(&devno, 0, 1, DEV_NAME);
	if (ret)
		return ret;
	driver_class = class_create(THIS_MODULE, DEV_NAME);
	if (IS_ERR(driver_class)) {
		ret = PTR_ERR(driver_class);
		goto out_region;
	}
	cdev_init(&km_storage.cdev, &keymaster_fops);
	km_storage.cdev.owner = THIS_MODULE;
	ret = cdev_add(&km_storage.cdev, devno, 1);
	if (ret)
		goto out_class;
	node = device_create(driver_class, NULL, devno, NULL, DEV_NAME);
	if (IS_ERR(node)) {
		ret = PTR_ERR(node);
		cdev_del(&km_storage.cdev);
		goto out_class;
	}
	smp_store_release(&keymaster_devp, &km_storage);
	return 0;
out_class:
	class_destroy(driver_class);
out_region:
	unregister_chrdev_region(devno, 1);
	return ret;
}

int keymaster_init(void)
{
	return begonia_io_result(BIO_KM_NODE, km_register());
}

void keymaster_exit(void)
{
	smp_store_release(&keymaster_devp, NULL);
	device_destroy(driver_class, devno);
	cdev_del(&km_storage.cdev);
	class_destroy(driver_class);
	unregister_chrdev_region(devno, 1);
}

MODULE_AUTHOR("Microtrust");
MODULE_LICENSE("Dual BSD/GPL");
module_init(keymaster_init);
module_exit(keymaster_exit);
