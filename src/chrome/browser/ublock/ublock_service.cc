// Copyright 2026 The tennessine Authors
// SPDX-License-Identifier: GPL-2.0-or-later

#include "chrome/browser/ublock/ublock_service.h"

#include <utility>

#include "base/functional/bind.h"
#include "base/functional/callback_helpers.h"
#include "base/one_shot_event.h"
#include "base/time/time.h"
#include "chrome/browser/profiles/profile.h"
#include "components/browser_traffic/browser_traffic.h"
#include "components/helium_services/extension_ids.h"
#include "components/pref_registry/pref_registry_syncable.h"
#include "components/prefs/pref_service.h"
#include "extensions/browser/api/storage/ublock_managed_storage.h"
#include "extensions/browser/extension_prefs.h"
#include "extensions/browser/extension_prefs_factory.h"
#include "extensions/browser/extension_registrar.h"
#include "extensions/browser/extension_registry.h"
#include "extensions/browser/extension_registry_factory.h"
#include "extensions/browser/extension_system.h"
#include "extensions/browser/extension_system_provider.h"
#include "extensions/browser/extensions_browser_client.h"
#include "extensions/common/extension.h"

namespace ublock {

namespace {

constexpr auto& kId = helium::kUBlockOriginComponentId;

// uBO's version when it was last loaded, empty if it never was. The
// downloaded copy's installer set it too.
constexpr char kInstalledVersionPref[] = "tennessine.ublock.installed_version";

bool ListsUpdateAutomatically() {
  const PrefService* local_state = browser_traffic::GetLocalState();
  return !local_state ||
         browser_traffic::FetchesAutomatically(
             *local_state, browser_traffic::Row::kContentBlocker);
}

}  // namespace

void RequestListsUpdate(Profile* profile) {
  profile->GetOriginalProfile()->GetPrefs()->SetInt64(
      extensions::kUBlockListsUpdateRequestPref,
      base::Time::Now().InMillisecondsSinceUnixEpoch());
}

bool ShouldAdd(Profile* profile) {
  // Removing uBO deletes its extension prefs, which nothing else does.
  return profile->GetPrefs()->GetString(kInstalledVersionPref).empty() ||
         extensions::ExtensionPrefs::Get(profile)->HasPrefForExtension(kId);
}

UBlockService::UBlockService(Profile* profile) : profile_(profile) {
  extensions::ExtensionSystem::Get(profile)->ready().Post(
      FROM_HERE, base::BindOnce(&UBlockService::OnExtensionsReady,
                                weak_factory_.GetWeakPtr()));
  base::RepeatingClosure changed = base::BindRepeating(
      &UBlockService::OnManagedStateChanged, base::Unretained(this));
  if (PrefService* local_state = browser_traffic::GetLocalState()) {
    traffic_registrar_.Init(local_state);
    browser_traffic::AddObserver(traffic_registrar_, changed,
                                 base::DoNothing());
  }
  profile_registrar_.Init(profile->GetPrefs());
  profile_registrar_.Add(extensions::kUBlockListsUpdateRequestPref, changed);
  managed_state_ = extensions::UBlockManagedState(*profile->GetPrefs());
  automatic_ = ListsUpdateAutomatically();
}

UBlockService::~UBlockService() = default;

// static
void UBlockService::RegisterProfilePrefs(
    user_prefs::PrefRegistrySyncable* registry) {
  registry->RegisterStringPref(kInstalledVersionPref, std::string());
  registry->RegisterInt64Pref(extensions::kUBlockListsUpdateRequestPref, 0);
}

void UBlockService::OnExtensionsReady() {
  // A downloaded copy was replaced by the built-in one as an update: its
  // extension prefs, with whether it was turned off, and its storage stay.
  if (const extensions::Extension* installed =
          extensions::ExtensionRegistry::Get(profile_)->GetInstalledExtension(
              kId)) {
    profile_->GetPrefs()->SetString(kInstalledVersionPref,
                                    installed->version().GetString());
  }
}

void UBlockService::OnManagedStateChanged() {
  // A request made while the row downloaded automatically doesn't carry over
  // once it stops (on request, or idle): the lists wait for a new one.
  const bool was_automatic =
      std::exchange(automatic_, ListsUpdateAutomatically());
  if (was_automatic && !automatic_) {
    profile_->GetPrefs()->ClearPref(extensions::kUBlockListsUpdateRequestPref);
    // Local State has the switch already: so that a kill can't leave the
    // request behind.
    profile_->GetPrefs()->CommitPendingWrite();
  }
  std::string state = extensions::UBlockManagedState(*profile_->GetPrefs());
  if (state == managed_state_) {
    return;
  }
  managed_state_ = std::move(state);
  if (extensions::ExtensionRegistry::Get(profile_)->enabled_extensions().Contains(
          kId)) {
    extensions::ExtensionRegistrar::Get(profile_)->ReloadExtension(kId);
  }
}

// static
UBlockServiceFactory* UBlockServiceFactory::GetInstance() {
  static base::NoDestructor<UBlockServiceFactory> instance;
  return instance.get();
}

UBlockServiceFactory::UBlockServiceFactory()
    : ProfileKeyedServiceFactory("UBlockService",
                                 ProfileSelections::BuildForRegularProfile()) {
  DependsOn(extensions::ExtensionPrefsFactory::GetInstance());
  DependsOn(extensions::ExtensionRegistryFactory::GetInstance());
  DependsOn(
      extensions::ExtensionsBrowserClient::Get()->GetExtensionSystemFactory());
}

UBlockServiceFactory::~UBlockServiceFactory() = default;

std::unique_ptr<KeyedService>
UBlockServiceFactory::BuildServiceInstanceForBrowserContext(
    content::BrowserContext* context) const {
  return std::make_unique<UBlockService>(Profile::FromBrowserContext(context));
}

bool UBlockServiceFactory::ServiceIsCreatedWithBrowserContext() const {
  return true;
}

void UBlockServiceFactory::RegisterProfilePrefs(
    user_prefs::PrefRegistrySyncable* registry) {
  UBlockService::RegisterProfilePrefs(registry);
}

}  // namespace ublock
