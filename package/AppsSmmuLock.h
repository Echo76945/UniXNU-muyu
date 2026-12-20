// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <kern/locks.h>
#include <IOKit/IOTypes.h>

extern lck_mtx_t muyu_apps_smmu_mutex;
class AppsSmmuLock {
    bool owned_ = true;
public:
    AppsSmmuLock() {lck_mtx_lock(&muyu_apps_smmu_mutex);}
    ~AppsSmmuLock() {if (owned_) lck_mtx_unlock(&muyu_apps_smmu_mutex);}
    bool ready() const {return true;}
    void transfer() {owned_ = false;}
    AppsSmmuLock(const AppsSmmuLock &) = delete;
    AppsSmmuLock &operator=(const AppsSmmuLock &) = delete;
};
